# temporalio for postprocessing workflow
from temporalio import activity, workflow
from temporalio.client import Client
from temporalio.common import RetryPolicy, SearchAttributeKey
from temporalio.exceptions import ActivityError
from temporalio.worker import Worker
# type: ignore  # Pylance may not recognize these imports, but they are valid in temporalio
# from temporalio.worker.workflow_sandbox import SandboxedWorkflowRunner, SandboxRestrictions
from dataclasses import dataclass
from datetime import datetime, timedelta
import subprocess
import logging
import os
import sys
from urllib.parse import urlparse
from typing import Optional
import secrets

# Import with sandbox passthrough for modules that use http.client and other restricted modules
with workflow.unsafe.imports_passed_through():
    from shared.events import (
        Events, EventField, EventStatus, EventInstructionAttribute, EventInstructionPostprocess,
        EventInstructionProcess, INSTRUCTION_VIDEO_DOWNLOAD_YT_DLP,
        INSTRUCTION_UPLOAD_KEY_DELETE, INSTRUCTION_UPLOAD_KEY_FILE_FILTER, INSTRUCTION_ACCESS_HTTP_SERVER,
        INSTRUCTION_ACCESS_KEY, INSTRUCTION_ACCESS_EXPIRE_AFTER_SECONDS,
        INSTRUCTION_ACCESS_NOTIFY_USER, INSTRUCTION_ACCESS_ADDITIONAL_EMAILS,
        INSTRUCTION_ACCESS_DELETE_ON_EXPIRE, INSTRUCTION_ACCESS_EMAIL_ATTACH_FILES,
        INSTRUCTION_TRANSCRIBE_TASK, INSTRUCTION_TRANSCRIBE_SOURCE_LANGUAGE
    )
    from shared.events_api import EventAPI
    from shared.users import UserField
    from shared.users_api import UserAPI
    from shared.access_api import AccessAPI, EXPIRE_AFTER_SECONDS
    from shared.access import AccessField, AccessType
    from shared.utilities import start_logging, start_debug
    from shared.constants import TEMPORAL_CLIENT_NAMESPACE, YTDLP_DEFAULTS
    from shared.constants import DATETIME_FORMAT, VIDEO_EXTENSION, DEBUG_MODULE_POSTPROCESS, LOG_POSTPROCESS_FILENAME, SFTP_ADMIN_USERNAME, SFTP_ADMIN_USER_IDENTITY_FILE, SFTP_RECORDINGS_DIR, RECORDINGS_DIR, ROUTE_LIST


start_logging(LOG_POSTPROCESS_FILENAME)
start_debug(DEBUG_MODULE_POSTPROCESS, os.getenv('DEBUG_PORT_CLIENT'))

def get_context_prefix() -> str:
    """Return a standardized log prefix with workflow and/or activity context.

    Works in both workflow and activity execution contexts.
    Example output:
      [Workflow: 'zoomrec-client-postprocess' Run: '1234abcd' Activity: 'postprocess_activity']
    """
    parts = []

    # Check if inside workflow
    try:
        wf_info = workflow.info()
        parts.append(f"Workflow:'{wf_info.workflow_id}' Run:'{wf_info.run_id}'")
    except Exception:
        pass  # Not in workflow context

    # Check if inside activity
    try:
        act_info = activity.info()
        parts.append(f"Workflow:'{act_info.workflow_id}' Activity:'{act_info.activity_type}' Run:'{act_info.workflow_run_id}' Activity: '{act_info.activity_type}'")
    except Exception:
        pass  # Not in activity context

    # Return formatted prefix
    if parts:
        return f"({' '.join(parts)})"
    return "[NoContext]"

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))

SERVER_USERNAME = os.getenv('SERVER_USERNAME')
SERVER_PASSWORD = os.getenv('SERVER_PASSWORD')
SERVER_URL = os.getenv('SERVER_URL')
SSH_SERVER_URL = os.getenv('SSH_SERVER_URL')
BASE_PATH = os.getenv('ZOOMREC_HOME')
if BASE_PATH is None:
    raise ValueError("ZOOMREC_HOME environment variable is not set")
REC_PATH = os.path.join(BASE_PATH, RECORDINGS_DIR)

# Temporal client (initialized on first use)
_temporal_client = None

# Import shared temporal utilities
from shared.temporal import get_temporal_client as _get_temporal_client


# Define desired postprocess execution order
def postprocess_order(step):
    EXECUTION_ORDER = [
        EventInstructionPostprocess.TRANSCRIBE.value,
        EventInstructionPostprocess.CUSTOM.value,
        EventInstructionPostprocess.UPLOAD.value,
        EventInstructionPostprocess.ACCESS.value,
    ]

    if not isinstance(step, dict):
        return len(EXECUTION_ORDER)
    for idx, key in enumerate(EXECUTION_ORDER):
        if key in step:
            return idx
    return len(EXECUTION_ORDER)

@dataclass
class UpdateStatusInput:
    event: dict
    client_id : str
    new_status: int

@activity.defn
async def updateStatus(input: UpdateStatusInput):
    with EventAPI(SERVER_URL, SERVER_USERNAME, SERVER_PASSWORD) as event_api:
        # Get current event status
        try:
            current_event = event_api.get(filters=[[EventField.KEY.value, "=", input.event[EventField.KEY.value]]])[0]

        except Exception as e:
            logging.warning(f"{get_context_prefix()} Failed to retrieve event '{Events.nameStr(input.event)}'. This can happen if was deleted when postprocessing took too long")
            return  

        # Update event status and assignment info
        input.event[EventField.STATUS.value] = input.new_status
        
        if input.client_id:
            input.event[EventField.ASSIGNED.value] = input.client_id
            input.event[EventField.ASSIGNED_TIMESTAMP.value] = Events.now(input.event).isoformat()
        else:
            input.event[EventField.ASSIGNED.value] = ""
            input.event[EventField.ASSIGNED_TIMESTAMP.value] = ""
    
        # Save changes
        event_api.update(input.event)
        logging.info(f"{get_context_prefix()} Successfully updated event status to '{EventStatus.get_description(input.new_status)}'")

@dataclass
class consolidateRecordingInput:
    recording_basename_path: str

@activity.defn
async def consolidateRecording(input: consolidateRecordingInput) -> Optional[str]:
    # Consolidate videos if multiple recordings of same meeting
    command = f"{SCRIPT_DIR}/concatenate_video.sh '{input.recording_basename_path}' {VIDEO_EXTENSION} yes"
    logging.debug(f"{get_context_prefix()} Consolidate video command: {command}")
    result = subprocess.run(command, shell=True, capture_output=True, text=True)
    if result.returncode != 0:
        logging.error(f"{get_context_prefix()} Error consolidating video: {result.stderr}")
        return None
    else:
        logging.debug(f"{get_context_prefix()} Consolidated video: {result.stdout}")
        return f"{input.recording_basename_path}.{VIDEO_EXTENSION}"

@dataclass
class getUserLoginInput:
    user_key: str

@activity.defn
async def getUserLogin(input: getUserLoginInput)->str:
    with UserAPI(SERVER_URL, SERVER_USERNAME, SERVER_PASSWORD) as user_api:
        user = user_api.get(filters=[[UserField.KEY.value, "=", input.user_key]])[0]
        return user[UserField.LOGIN.value]

@dataclass
class ProvideAccessInput:
    event: dict
    access_config: dict
    resource: str
    user_key: str
    
@activity.defn
async def provideAccess(input: ProvideAccessInput) -> dict:
    """Create HTTP server access for the recording.
    
    Args:
        input: ProvideAccessInput containing event, access config, resource, and user_key
        
    Returns:
        dict: Result of the access creation
    """
    try:
        with AccessAPI(SERVER_URL, SERVER_USERNAME, SERVER_PASSWORD) as access_api:
            # Extract optional parameters
            expire_after_seconds = None
            if INSTRUCTION_ACCESS_EXPIRE_AFTER_SECONDS in input.access_config:
                expire_after_seconds = input.access_config[INSTRUCTION_ACCESS_EXPIRE_AFTER_SECONDS]
            
            notify_user = input.access_config.get(INSTRUCTION_ACCESS_NOTIFY_USER)
            additional_emails = input.access_config.get(INSTRUCTION_ACCESS_ADDITIONAL_EMAILS)
            if additional_emails:
                additional_emails = [email.strip() for email in additional_emails.split(',')]
            
            delete_on_expire = input.access_config.get(INSTRUCTION_ACCESS_DELETE_ON_EXPIRE)
            
            # Extract email_attach_files for temporary storage (not in DB)
            email_attach_files = input.access_config.get(INSTRUCTION_ACCESS_EMAIL_ATTACH_FILES)
            if email_attach_files:
                # Split by comma and strip whitespace
                email_attach_files = [pattern.strip() for pattern in email_attach_files.split(',')]

            access_key = input.access_config.get(INSTRUCTION_ACCESS_KEY)
            if access_key is None:
                # generate random access key
                access_key = secrets.token_hex(16)

            access = access_api.create({
                AccessField.USER_KEY.value: input.user_key,
                AccessField.RESOURCE.value: input.resource,
                AccessField.ACCESS_KEY.value: access_key,
                AccessField.ACCESS_TYPE.value: AccessType.HTTP_SERVER_ACCESS.value,
                AccessField.NOTIFY_USER.value: notify_user,
                AccessField.ADDITIONAL_EMAILS.value: additional_emails,
                AccessField.DELETE_ON_EXPIRE.value: delete_on_expire
            }, expire_after_seconds=expire_after_seconds, email_attach_files=email_attach_files)
            
            logging.info(f"{get_context_prefix()} Successfully created HTTP access for {input.resource}")
            return access
    except Exception as e:
        logging.error(f"{get_context_prefix()} Failed to create HTTP access: {str(e)}")
        raise

@dataclass
class executePostprocessStepInput:
    event: dict
    step: str
    command: str
    filename_postprocess : str
    
@activity.defn
async def executePostprocessStep(input: executePostprocessStepInput):
    postprocessing_step_start = Events.now(input.event)
    logging.info(f"{get_context_prefix()} Started postprocessing step '{input.step}' at {postprocessing_step_start.strftime(DATETIME_FORMAT)}")

    logging.debug(f"{get_context_prefix()} Postprocessing step '{input.step}' command: {input.command}")
    postprocess_proc = subprocess.Popen(
        input.command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, shell=True, preexec_fn=os.setsid)
    if postprocess_proc:
        stdout, stderr = postprocess_proc.communicate()
        if postprocess_proc.returncode == 0:
            postprocessing_step_end = Events.now(input.event)
            postprocessing_step_duration = postprocessing_step_end - postprocessing_step_start
            logging.info(f"{get_context_prefix()} Postprocessing step '{input.step}' completed successfully at {postprocessing_step_end.strftime(DATETIME_FORMAT)} after {str(postprocessing_step_duration).split('.')[0]}")
        else:
            txt = f"Postprocessing step '{input.step}' failed with return code: {postprocess_proc.returncode} and error: {stderr.decode().strip()}"
            logging.error(f"{get_context_prefix()} {txt}")
            raise RuntimeError(txt)
        # debug output
        logging.debug(f"{get_context_prefix()} Postprocessing step '{input.step}' stdout: {stdout.decode().strip()}")
        logging.debug(f"{get_context_prefix()} Postprocessing step '{input.step}' stderr: {stderr.decode().strip()}")
    else:
        logging.error(f"{get_context_prefix()} Postprocessing step '{input.step}' failed to start.")
        raise RuntimeError(f"Postprocessing step '{input.step}' failed to start.")

def _effective_referer(url, referrer, page_url):
    """Referer to send yt-dlp: the embedding page URL.

    Embed-only videos (e.g. Vimeo privacy 'embed only') are rejected by the
    platform unless the Referer domain is the whitelisted embedding page.
    Falls back referrer -> page_url, skipping self-referrers (same host as
    the target URL) and invalid values.
    """
    try:
        target_host = urlparse(url).hostname
    except Exception:
        target_host = None
    for candidate in (referrer, page_url):
        if not candidate or candidate == "unknown":
            continue
        try:
            parsed = urlparse(candidate)
        except Exception:
            continue
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            continue
        if target_host and parsed.hostname == target_host:
            continue  # self-referrer cannot satisfy embed privacy checks
        return candidate
    return None

def build_ytdlp_command(url, referrer, filename, page_url=None, options=None):
    """yt-dlp argv (list form, no shell) downloading to an mp4 file at filename."""
    settings = {**YTDLP_DEFAULTS, **(options or {})}
    command = [sys.executable, "-m", "yt_dlp"]
    if settings["no-playlist"]:
        command.append("--no-playlist")
    if settings["referer"] == "auto":
        settings["referer"] = _effective_referer(url, referrer, page_url)
    for key in ("format", "merge-output-format", "sponsorblock-remove", "referer"):
        if settings[key]:
            command.extend([f"--{key}", settings[key]])
    command.extend(["-o", filename, "--", url])
    return command

def download_video_file(url, referrer, filename, page_url=None, options=None):
    """Download url to filename (mp4) with yt-dlp. Returns True on verified success."""
    command = build_ytdlp_command(url, referrer, filename, page_url=page_url, options=options)
    logging.info(f"{get_context_prefix()} Downloading video with command: {' '.join(command)}")
    try:
        result = subprocess.run(command, capture_output=True, text=True)
    except Exception as e:
        logging.error(f"{get_context_prefix()} Failed to start yt-dlp: {e}")
        return False
    if result.returncode != 0:
        logging.error(f"{get_context_prefix()} yt-dlp failed (exit {result.returncode}):\n{result.stderr[-4000:]}")
        return False
    if not os.path.exists(filename) or os.path.getsize(filename) == 0:
        logging.error(f"{get_context_prefix()} yt-dlp reported success but file is missing/empty: {filename}")
        return False
    logging.info(f"{get_context_prefix()} Downloaded video to {filename}")
    return True

@dataclass
class YtDownloadInput:
    url: str
    referrer: str
    filename: str
    recording_basename: str
    event: dict
    client_id: str
    page_url: str = ""

@activity.defn
async def ytDownload(input: YtDownloadInput):
    """Download the video of a VIDEO_DOWNLOAD event to its mp4 file (retried by Temporal)."""
    logging.info(f"{get_context_prefix()} Starting yt-dlp download of '{input.url}' to '{input.filename}' (referrer: {input.referrer}, page_url: {input.page_url})")
    process = Events.get_instruction_attribute(EventInstructionAttribute.PROCESS, input.event)
    download = Events.get_process_config(process, EventInstructionProcess.VIDEO_DOWNLOAD.value)
    options = download.get(INSTRUCTION_VIDEO_DOWNLOAD_YT_DLP)
    if not download_video_file(input.url, input.referrer, input.filename, page_url=input.page_url, options=options):
        raise RuntimeError(f"yt-dlp download failed for '{input.url}' (referrer: {input.referrer}, page_url: {input.page_url})")
    logging.info(f"{get_context_prefix()} yt-dlp download completed: '{input.filename}'")

@dataclass
class NotifyUserInput:
    event: dict
    message: str
    subject: str

@activity.defn
async def notifyUser(input: NotifyUserInput):
    """Notify the event owner; failures are logged, never raised (must not mask the original error)."""
    user_key = input.event.get(EventField.USER_KEY.value)
    if not user_key:
        return
    try:
        with UserAPI(SERVER_URL, SERVER_USERNAME, SERVER_PASSWORD) as user_api:
            user_api.notify(user_key=user_key, message=input.message, subject=input.subject)
    except Exception as e:
        logging.error(f"{get_context_prefix()} Error sending notification: {e}")

async def _execute_postprocess_steps(skipped_tasks, event, recording_basename, postprocess_sorted, filename_postprocess):
    """Execute the configured postprocessing steps (shared by recording and video-download workflows)."""
    postprocessing_start = Events.now(event)
    logging.info(f"{get_context_prefix()} Started postprocessing for '{recording_basename}' at {postprocessing_start.strftime(DATETIME_FORMAT)}")

    # build postprocessing command
    for step in postprocess_sorted:
        command = None
        for key, value in step.items():
            match key:
                case EventInstructionPostprocess.TRANSCRIBE.value:
                    if isinstance(value, dict):
                        task = value.get(INSTRUCTION_TRANSCRIBE_TASK, "transcribe")
                        source_language = value.get(INSTRUCTION_TRANSCRIBE_SOURCE_LANGUAGE)
                    else:
                        task = "transcribe"
                        source_language = None

                    if source_language:
                        task_parma = f"{task}={source_language}"
                    else:
                        task_parma = task

                    command = f"{SCRIPT_DIR}/transcribe_video.sh {task_parma} {filename_postprocess}"
                                          
                case EventInstructionPostprocess.UPLOAD.value:
                    if SSH_SERVER_URL:
                        user_login = await workflow.execute_activity(
                            getUserLogin,
                            getUserLoginInput(
                                user_key=event[EventField.USER_KEY.value]
                            ),
                            summary=f"Get User login for User with key: '{event[EventField.USER_KEY.value]}'",
                            start_to_close_timeout=timedelta(minutes=10)
                        )
                        file_filter = value.get(INSTRUCTION_UPLOAD_KEY_FILE_FILTER, "")
                        command = (
                            f"{SCRIPT_DIR}/sftp_upload.sh '{REC_PATH}/{recording_basename}' "
                            f"'{SFTP_ADMIN_USERNAME}@{SSH_SERVER_URL}' "
                            f"'{BASE_PATH}/{SFTP_ADMIN_USER_IDENTITY_FILE}' "
                            f"'{user_login}/{SFTP_RECORDINGS_DIR}' {value[INSTRUCTION_UPLOAD_KEY_DELETE] if INSTRUCTION_UPLOAD_KEY_DELETE in value else 'true'} "
                            f"'{file_filter}'"
                        )
                    else:
                        logging.error(f"{get_context_prefix()} SFTP transfer to server cannot be initiated: SSH_SERVER_URL not specified.")
                case EventInstructionPostprocess.CUSTOM.value:
                    # Handle both single task (dict) and multiple tasks (list)
                    tasks = value if isinstance(value, list) else [value]
                    commands = []
                    
                    for task in tasks:
                        if not isinstance(task, dict) or 'task' not in task:
                            logging.error(f"{get_context_prefix()} Invalid custom task format: {task}")
                            continue
                        
                        # Build command for this task
                        script_name = task['task']
                        script_path = f"{SCRIPT_DIR}/{script_name}"
                        
                        # causes error: Cannot access os.path.isfile from inside a workflow
                        # # Check if script exists and is executable
                        # if not os.path.isfile(script_path) or not os.access(script_path, os.X_OK):
                        #     logging.error(f"Script not found or not executable: {script_path}")
                        #     continue
                        
                        # Build the command with the script and its arguments
                        cmd = f"{script_path} {filename_postprocess}"
                        for param, param_value in task.items():
                            if param != 'task':  # Skip task as it's used as script name
                                cmd += f" --{param} '{param_value}'"  # Quote the parameter value
                        commands.append(cmd)
                    
                    # Join commands with && to run them sequentially
                    command = " && ".join(commands) if commands else ""

                case EventInstructionPostprocess.ACCESS.value:
                    # Handle HTTP server access configuration
                    access_configs = step.get(EventInstructionPostprocess.ACCESS.value, [])
                    for access_config in access_configs:
                        if INSTRUCTION_ACCESS_HTTP_SERVER in access_config:
                            await workflow.execute_activity(
                                provideAccess,
                                ProvideAccessInput(
                                    event=event,
                                    access_config=access_config[INSTRUCTION_ACCESS_HTTP_SERVER],
                                    resource=recording_basename,
                                    user_key=event[EventField.USER_KEY.value]
                                ),
                                summary=f"Create HTTP access for resource: '{recording_basename}'",
                                start_to_close_timeout=timedelta(minutes=5)
                            )
                case _:
                    logging.error(f"{get_context_prefix()} Unknown postprocessing step: '{key}'")
                    continue
        if command:
            # Check if this step should be skipped
            if key in skipped_tasks:
                logging.info(f"{get_context_prefix()} Skipping execution of postprocessing step '{key}' as requested")
                continue
                
            await workflow.execute_activity(
                executePostprocessStep,
                executePostprocessStepInput(
                    event=event,
                    step=key,
                    command=command,
                    filename_postprocess=filename_postprocess,
                ),
                summary=f"Execute postprocessing step '{key}' for '{recording_basename}'",
                start_to_close_timeout=timedelta(hours=4)
            )

EVENT_SEARCH_ATTRIBUTE = SearchAttributeKey.for_keyword_list("Event")
USER_LOGIN_SEARCH_ATTRIBUTE = SearchAttributeKey.for_keyword("User_Login")


def _upsert_event_search_attribute(event: dict) -> None:
    key = event[EventField.KEY.value]
    title = event[EventField.TITLE.value]
    if workflow.patched("event-keyword-list"):
        workflow.upsert_search_attributes([EVENT_SEARCH_ATTRIBUTE.value_set([key, title])])
    else:
        workflow.upsert_search_attributes({"Event_Key": [key]})
        workflow.upsert_search_attributes({"Event_Title": [title]})


async def _index_user_login(event: dict) -> None:
    user_key = event.get(EventField.USER_KEY.value)
    if not user_key or not workflow.patched("index-user-login"):
        return

    try:
        user_login = await workflow.execute_activity(
            getUserLogin,
            getUserLoginInput(user_key=user_key),
            schedule_to_close_timeout=timedelta(seconds=10),
            retry_policy=RetryPolicy(maximum_attempts=2),
        )
    except ActivityError:
        workflow.logger.warning("Could not look up the event owner's login")
        return

    if user_login:
        workflow.upsert_search_attributes([USER_LOGIN_SEARCH_ATTRIBUTE.value_set(user_login)])


@dataclass
class PostprocessWorkflowInput:
    recording_basename: str
    event: dict
    client_id: str
    postprocess_sorted: list
    wait_time_minutes: int
    
@workflow.defn
class PostprocessWorkflow:
    def __init__(self):
        self.skipped_tasks = set()
        self.ready = False

    @workflow.signal(name="skipSteps")
    def skip_steps_signal(self, task_names) -> None:
        """Signal handler to skip specific postprocessing steps.
        
        Args:
            task_names: A single task name (str) or list of task names to skip
        """
        if isinstance(task_names, str):
            task_names = [task_names]
        self.skipped_tasks.update(task_names)
        logging.info(f"{get_context_prefix()} Added tasks to skip: {', '.join(task_names)}")

    @workflow.signal
    def hostEndedMeeting(self) -> None:
        """Signal handler to trigger immediate continuation of postprocessing."""
        self.ready = True
        logging.info(f"{get_context_prefix()} Received hostEndedMeeting signal, proceeding with postprocessing")

    def should_skip_step(self, step_name: str) -> bool:
        """Check if the current step should be skipped.
        
        Args:
            step_name: Name of the step to check
            
        Returns:
            bool: True if the step should be skipped, False otherwise
        """
        if step_name in self.skipped_tasks:
            return True
        return False

    @workflow.run
    async def run(self, input: PostprocessWorkflowInput):
        _upsert_event_search_attribute(input.event)
        dtstart = datetime.strptime( input.event[EventField.DTSTART.value], DATETIME_FORMAT)
        dtstart = Events.replaceTimezone(dtstart, input.event[EventField.TIMEZONE.value])
        workflow.upsert_search_attributes({"Event_Start": [dtstart.isoformat()]})
        workflow.upsert_search_attributes({"Event_Start_Instance": [input.event['dtstart_instance']]})
        workflow.upsert_search_attributes({"Event_Filename": [input.recording_basename]})
        await _index_user_login(input.event)

        # Wait for signal or timeout before starting postprocessing
        logging.info(f"{get_context_prefix()} Waiting for hostEndedMeeting signal or {input.wait_time_minutes} minute timeout")
        
        try:
            await workflow.wait_condition(
                lambda: self.ready,
                timeout=timedelta(minutes=input.wait_time_minutes),
            )
        except TimeoutError:
            # Timeout is expected - continue with postprocessing
            logging.info(f"{get_context_prefix()} Timeout expired, proceeding with postprocessing")
        logging.info(f"{get_context_prefix()} Proceeding with postprocessing")

        # set status to POSTPROCESS
        update_status_input = UpdateStatusInput(
                event=input.event,
                client_id=input.client_id,
                new_status=EventStatus.POSTPROCESS.value
            )
        await workflow.execute_activity(
            updateStatus,
            update_status_input,
            summary=f"Update Status to '{EventStatus.get_description(update_status_input.new_status)}'",
            start_to_close_timeout=timedelta(minutes=10)
        )

        # concatenate video
        filename_postprocess = await workflow.execute_activity(
            consolidateRecording,
            consolidateRecordingInput(
                recording_basename_path=f"{REC_PATH}/{input.recording_basename}"
            ),
            start_to_close_timeout=timedelta(hours=2),
            summary=f"Consolidate recording for '{input.recording_basename}'"
        )

        # Check if consolidation succeeded
        if not filename_postprocess:
            raise RuntimeError(f"Failed to consolidate recording for '{input.recording_basename}'. Aborting postprocessing.")

        # build postprocessing command
        await _execute_postprocess_steps(self.skipped_tasks, input.event, input.recording_basename, input.postprocess_sorted, filename_postprocess)

        # set status to ENDED
        update_status_input = UpdateStatusInput(
                event=input.event,
                client_id=input.client_id,
                new_status=EventStatus.ENDED.value
            )
        await workflow.execute_activity(
            updateStatus,
            update_status_input,
            summary=f"Update Status to '{EventStatus.get_description(update_status_input.new_status)}'",
            start_to_close_timeout=timedelta(minutes=10)
        )

@dataclass
class VideoDownloadWorkflowInput:
    url: str
    referrer: str
    filename: str
    recording_basename: str
    event: dict
    client_id: str
    postprocess_sorted: list
    page_url: str = ""

@workflow.defn
class VideoDownloadWorkflow:
    """Download a VIDEO_DOWNLOAD event with yt-dlp, then run the shared postprocessing steps.

    Distinct workflow type from PostprocessWorkflow (Zoom recordings): no
    wait-for-meeting-end and no consolidation - the yt-download activity
    produces the final mp4 directly. Step execution is shared.
    """

    def __init__(self):
        self.skipped_tasks = set()

    @workflow.signal(name="skipSteps")
    def skip_steps_signal(self, task_names) -> None:
        if isinstance(task_names, str):
            task_names = [task_names]
        self.skipped_tasks.update(task_names)
        logging.info(f"{get_context_prefix()} Added tasks to skip: {', '.join(task_names)}")

    def should_skip_step(self, step_name: str) -> bool:
        return step_name in self.skipped_tasks

    @workflow.run
    async def run(self, input: VideoDownloadWorkflowInput):
        _upsert_event_search_attribute(input.event)
        dtstart = datetime.strptime(input.event[EventField.DTSTART.value], DATETIME_FORMAT)
        dtstart = Events.replaceTimezone(dtstart, input.event[EventField.TIMEZONE.value])
        workflow.upsert_search_attributes({"Event_Start": [dtstart.isoformat()]})
        workflow.upsert_search_attributes({"Event_Start_Instance": [input.event['dtstart_instance']]})
        workflow.upsert_search_attributes({"Event_Filename": [input.recording_basename]})
        await _index_user_login(input.event)

        # set status to POSTPROCESS
        await workflow.execute_activity(
            updateStatus,
            UpdateStatusInput(
                event=input.event,
                client_id=input.client_id,
                new_status=EventStatus.POSTPROCESS.value
            ),
            summary=f"Update Status to '{EventStatus.get_description(EventStatus.POSTPROCESS.value)}'",
            start_to_close_timeout=timedelta(minutes=10)
        )

        # download the video with yt-dlp (retried by Temporal)
        try:
            await workflow.execute_activity(
                ytDownload,
                YtDownloadInput(
                    url=input.url,
                    referrer=input.referrer,
                    filename=input.filename,
                    recording_basename=input.recording_basename,
                    event=input.event,
                    client_id=input.client_id,
                    page_url=input.page_url
                ),
                summary=f"yt-dlp download of '{input.url}'",
                start_to_close_timeout=timedelta(hours=12),
                retry_policy=RetryPolicy(
                    maximum_attempts=5,
                    initial_interval=timedelta(seconds=30),
                    backoff_coefficient=2.0,
                    maximum_interval=timedelta(minutes=10),
                )
            )
        except Exception as e:
            logging.error(f"{get_context_prefix()} Video download failed for '{input.recording_basename}': {e}")
            await workflow.execute_activity(
                notifyUser,
                NotifyUserInput(
                    event=input.event,
                    message=f"⚠️ Failed to download video for event: {Events.nameStr(input.event)}",
                    subject="⚠️ Video Download Failed"
                ),
                summary=f"Notify user about failed video download of '{input.recording_basename}'",
                start_to_close_timeout=timedelta(minutes=10)
            )
            raise

        # run the shared postprocessing steps on the downloaded file
        await _execute_postprocess_steps(self.skipped_tasks, input.event, input.recording_basename, input.postprocess_sorted, input.filename)

        # set status to ENDED
        await workflow.execute_activity(
            updateStatus,
            UpdateStatusInput(
                event=input.event,
                client_id=input.client_id,
                new_status=EventStatus.ENDED.value
            ),
            summary=f"Update Status to '{EventStatus.get_description(EventStatus.ENDED.value)}'",
            start_to_close_timeout=timedelta(minutes=10)
        )

def generate_workflow_id(recording_basename: str) -> str:
    """Generate a unique workflow ID for a postprocessing workflow.
    
    Args:
        recording_basename: Base name of the recording file
        
    Returns:
        Unique workflow ID string
    """
    return f"zoomrec-client-postprocess-{recording_basename}"

async def get_temporal_client():
    """Get or create a shared Temporal client connection.

    Returns:
        Temporal Client instance or None if connection fails
    """
    global _temporal_client

    if _temporal_client is None:
        TEMPORAL_SERVER = os.environ["TEMPORAL_SERVER"]
        logging.info(f"Creating Temporal client connection to {TEMPORAL_SERVER} in {TEMPORAL_CLIENT_NAMESPACE}")
        _temporal_client = await _get_temporal_client(
            TEMPORAL_SERVER, namespace=TEMPORAL_CLIENT_NAMESPACE,
        )
        if _temporal_client:
            logging.info("Temporal client connected")
        else:
            logging.error("Postprocessing will not run until Temporal server is available.")

    return _temporal_client


def _prepare_postprocess(postprocess):
    """Normalize postprocess steps: extract http-server-access to a standalone
    ACCESS step and sort into execution order. Mutates upload dicts in place
    (same behavior as the original schedulePostprocess preprocessing)."""
    postprocess = list(postprocess) if isinstance(postprocess, list) else []
    for step in postprocess:
        if isinstance(step, dict) and EventInstructionPostprocess.UPLOAD.value in step:
            upload_config = step[EventInstructionPostprocess.UPLOAD.value]
            if isinstance(upload_config, dict) and INSTRUCTION_ACCESS_HTTP_SERVER in upload_config:
                access_config = upload_config[INSTRUCTION_ACCESS_HTTP_SERVER]
                del upload_config[INSTRUCTION_ACCESS_HTTP_SERVER]
                postprocess.append({
                    EventInstructionPostprocess.ACCESS.value: [
                        {INSTRUCTION_ACCESS_HTTP_SERVER: access_config}
                    ]
                })
                break  # Only process first upload with http-server-access
    return sorted(postprocess, key=postprocess_order)

def generate_video_download_workflow_id(event_key: str) -> str:
    """Deterministic workflow ID per event: rescheduling after a client restart
    reuses/returns the running workflow instead of duplicating the download."""
    return f"zoomrec-video-download-{event_key}"

async def scheduleVideoDownload(url, referrer, filename, recording_basename, event, client_id, postprocess, page_url=""):
    """Start the VideoDownloadWorkflow for a VIDEO_DOWNLOAD event.

    Returns the workflow handle, or None if the Temporal client is unavailable.
    An already-running workflow for this event is returned as-is.
    """
    client = await get_temporal_client()
    if client is None:
        logging.error("Cannot schedule video download: Temporal client is None (connection failed)")
        return None

    workflow_id = generate_video_download_workflow_id(event.get(EventField.KEY.value, recording_basename))

    try:
        existing_handle = client.get_workflow_handle(workflow_id)
        workflow_description = await existing_handle.describe()
        status_name = getattr(workflow_description.status, "name", str(workflow_description.status))
        if status_name == "RUNNING":
            logging.info(f"Video download workflow '{workflow_id}' already running")
            return existing_handle
        logging.info(f"Video download workflow '{workflow_id}' exists with closed status {status_name}; starting new run")
    except Exception:
        pass

    handle = await client.start_workflow(
        VideoDownloadWorkflow.run,
        VideoDownloadWorkflowInput(
            url=url,
            referrer=referrer,
            filename=filename,
            recording_basename=recording_basename,
            event=event,
            client_id=client_id,
            postprocess_sorted=_prepare_postprocess(postprocess),
            page_url=page_url or ""
        ),
        id=workflow_id,
        task_queue="postprocess-task-queue",
    )
    logging.info(f"Scheduled video download with workflow id: '{workflow_id}' and handle: '{handle.id}'")
    return handle

async def schedulePostprocess(postprocess, recording_basename, event, client_id, wait_time_minutes):
    """Schedule a postprocessing workflow for a recording.
    
    This function reuses a shared Temporal client connection, allowing
    multiple calls without creating new connections each time.
    If a workflow with the same ID already exists, it returns the existing handle.
    
    Args:
        postprocess: List of postprocessing instructions
        recording_basename: Base name of the recording file
        event: Event dictionary using EventField keys
        client_id: ID of the client scheduling the postprocess
        wait_time_minutes: Maximum wait time in minutes before auto-continuing
        
    Returns:
        Workflow handle for the started or existing workflow, or None if connection failed
    """
    # Get shared Temporal client
    client = await get_temporal_client()
    if client is None:
        logging.error("Cannot schedule postprocessing: Temporal client is None (connection failed)")
        return None
    
    # Generate workflow ID
    workflow_id = generate_workflow_id(recording_basename)
    
    # Check if workflow already exists
    try:
        existing_handle = client.get_workflow_handle(workflow_id)
        workflow_description = await existing_handle.describe()
        logging.info(f"Workflow '{workflow_id}' already exists with status: {workflow_description.status}")
        return existing_handle
    except Exception:
        # Workflow doesn't exist, proceed to create it
        pass

    if isinstance(postprocess, list) and len(postprocess) > 0:

        postprocess_sorted = _prepare_postprocess(postprocess)
        
        # Start the workflow
        handle = await client.start_workflow(
            PostprocessWorkflow.run,
            PostprocessWorkflowInput(
                recording_basename=recording_basename,
                event=event,
                client_id=client_id,
                postprocess_sorted=postprocess_sorted,
                wait_time_minutes=wait_time_minutes
            ),
            id=workflow_id,
            task_queue="postprocess-task-queue",
        )
        
        logging.info(f"Scheduled posprocessing with workflow id: '{workflow_id}' and handle: '{handle.id}'")
        return handle
    else:
        logging.error("No postprocessing instructions found for '{recording_basename}'")
        return None

async def triggerPostprocessContinuation(recording_basename: str):
    """Trigger immediate continuation of a waiting postprocessing workflow.
    
    This function sends a hostEndedMeeting signal to a workflow that is currently
    waiting for the signal or timeout. This should be called when the meeting
    ends successfully to avoid waiting for the timeout.
    
    Args:
        recording_basename: Base name of the recording file (used to generate workflow ID)
        
    Returns:
        True if signal was sent successfully, False otherwise
    """
    # Get shared Temporal client
    client = await get_temporal_client()
    if client is None:
        logging.error("Cannot trigger postprocessing continuation: Temporal client is None (connection failed)")
        return False
    
    # Generate workflow ID
    workflow_id = generate_workflow_id(recording_basename)
    
    try:
        # Get workflow handle
        handle = client.get_workflow_handle(workflow_id)
        
        # Send hostEndedMeeting signal
        await handle.signal(PostprocessWorkflow.hostEndedMeeting)
        logging.info(f"Successfully sent hostEndedMeeting signal to workflow '{workflow_id}'")
        return True
    except Exception as e:
        logging.error(f"Failed to send hostEndedMeeting signal to workflow '{workflow_id}': {e}")
        return False

async def main():
    """Main function to start the Temporal worker for postprocessing.
    
    This worker will listen for postprocessing workflow tasks and execute
    the registered activities (updateStatus, consolidateRecording, getUserLogin, executePostprocessStep).
    """
    
    # Get shared Temporal client
    client = await get_temporal_client()
    if client is None:
        logging.error("Cannot start Temporal worker: Temporal client is None")
        return

    logging.info("Connected to Temporal server")

    worker = Worker(
        client,
        task_queue="postprocess-task-queue",
        workflows=[PostprocessWorkflow, VideoDownloadWorkflow],
        activities=[
            updateStatus,
            consolidateRecording,
            getUserLogin,
            executePostprocessStep,
            provideAccess,
            ytDownload,
            notifyUser
        ]
    )
    
    logging.info("Starting Temporal worker for postprocessing...")
    
    # Run the worker
    await worker.run()


if __name__ == "__main__":
    """Entry point for running the postprocessing worker."""
    import asyncio
    
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        logging.info("Postprocessing worker stopped by user")
    except Exception as e:
        logging.error(f"Error running postprocessing worker: {e}")
        raise
