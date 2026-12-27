#!/usr/bin/env python

# pylint: disable=unused-argument, wrong-import-position
from telegram import __version__ as TG_VER
try:
    from telegram import __version_info__
except ImportError:
    __version_info__ = (0, 0, 0, 0, 0)  # type: ignore[assignment]

if __version_info__ < (20, 0, 0, "alpha", 1):
    raise RuntimeError(
        f"This example is not compatible with your current PTB version {TG_VER}" )
from telegram import ForceReply, Update
from telegram.ext import Application, CommandHandler, ContextTypes, MessageHandler, filters
from datetime import datetime
import asyncio
import os
from requests.exceptions import HTTPError, RequestException

from shared.api_keys_api import ApiKeyAPI
from shared.api_keys import ApiKeyField, ApiKeyScope, ApiKeyStatus
from shared.msg_telegram import is_telegram_admin as is_admin
from shared.events_api import EventAPI
from shared.users_api import UserAPI
from shared.access_api import AccessAPI, EXPIRE_AFTER_SECONDS
from shared.events import Events, EventField, EventType, EventStatus, EVENT_DEFAULT_VALUES
from shared.users import MessengerAttribute, Users, UserField, UserRole
from shared.access import AccessField, AccessType
from shared.constants import DATE_FORMAT, TIME_FORMAT, DATETIME_FORMAT, LOG_TELEGRAM_BOT_FILENAME, DEBUG_MODULE_TELEGRAM_BOT   
from shared.utilities import start_logging, start_debug
import logging

start_logging(LOG_TELEGRAM_BOT_FILENAME)
start_debug(DEBUG_MODULE_TELEGRAM_BOT, os.getenv('DEBUG_PORT_SERVER'))

logging.info("Starting Telegram bot")

# get env vars
TELEGRAM_BOT_TOKEN = os.getenv('TELEGRAM_BOT_TOKEN')
SERVER_URL = os.getenv('SERVER_URL')
SERVER_USERNAME = os.getenv('SERVER_USERNAME')
SERVER_PASSWORD = os.getenv('SERVER_PASSWORD')

# Define the number of events per page
PAGE_EVENTS = 5

# Define the number of users per page
PAGE_USERS = 5

# Define the number of access records per page
PAGE_ACCESS = 5

# Constants for event commands
CMD_ADD_EVENT = "add_event"
CMD_LIST_EVENT = "list_event"
CMD_MODIFY_EVENT = "modify_event"
CMD_DELETE_EVENT = "delete_event"

# Constants for user commands
CMD_ADD_USER = "add_user"
CMD_MODIFY_USER = "modify_user"
CMD_DELETE_USER = "delete_user"
CMD_LIST_USER = "list_user"

# Constants for other commands
CMD_INFO = "info"
CMD_CLIENT = "client"
CMD_HELP = "help"

# Constants for access commands
CMD_ADD_ACCESS = "add_access"
CMD_LIST_ACCESS = "list_access"
CMD_MODIFY_ACCESS = "modify_access"
CMD_DELETE_ACCESS = "delete_access"

CMD_CREATE_API_KEY = "create_api_key"
CMD_LIST_API_KEY = "list_api_key"
CMD_REVOKE_API_KEY = "revoke_api_key"
USAGE_CREATE_API_KEY = (f"/{CMD_CREATE_API_KEY} <scope> [login] - create a key and show its secret once. "
                        f"Available scopes: {', '.join(scope.value for scope in ApiKeyScope)}")
USAGE_LIST_API_KEY = f"/{CMD_LIST_API_KEY} [login] - list your API keys"
USAGE_REVOKE_API_KEY = f"/{CMD_REVOKE_API_KEY} <key> [login] - revoke an API key"

# sample requests for events
EXAMPLE_ADD_EVENT1   = f'/{CMD_ADD_EVENT} "important meeting" johndoe 31/12/2025 14:00 America/New_York 60 123456789 mymeetingpassword'
EXAMPLE_ADD_EVENT2   = f'/{CMD_ADD_EVENT} "new year time square" johndoe 31/12/2025 23:45 America/New_York 60 "https://zoom.us/123" "record,transcribe"'
EXAMPLE_LIST_EVENT     = f'/{CMD_LIST_EVENT} "new year time square"'
EXAMPLE_MODIFY_EVENT   = f'/{CMD_MODIFY_EVENT} 2 title "harbour bridge" timezone Australia/Sydney time 23:55'
EXAMPLE_DELETE_EVENT   = f'/{CMD_DELETE_EVENT} "harbour bridge"'

# Usage help for event commands
USAGE_ADD_EVENT =       f"/{CMD_ADD_EVENT} <title> <user login> <date> <time> <timezone> <duration> <id/url> [required with id: <password>] [optional instruction, default is '{EVENT_DEFAULT_VALUES[EventField.INSTRUCTION.value]}']\n" + \
                        f"example: {EXAMPLE_ADD_EVENT1}\n" + \
                        f"example:{EXAMPLE_ADD_EVENT2}"
USAGE_LIST_EVENT =      f"/{CMD_LIST_EVENT} [optional: <page number> or <search term>] - list a particular page if number of events exceeds {PAGE_EVENTS} or provide a search term\n" + \
                        f"example:{EXAMPLE_LIST_EVENT}"
USAGE_MODIFY_EVENT =    f"/{CMD_MODIFY_EVENT} <index or search term> <attribute name1> <new attribute value1> <attribute name2> <new attribute value2> ... Note: search term needs to result in single hit to be processed.\n" + \
                        f"example:{EXAMPLE_MODIFY_EVENT}"
USAGE_DELETE_EVENT =    f"/{CMD_DELETE_EVENT} <index or search term>. Note: search term needs to result in single hit to be processed.\n" + \
                        f"example:{EXAMPLE_DELETE_EVENT}"

# sample requests for events
EXAMPLE_ADD_USER     = f'/{CMD_ADD_USER} "John Doe" johndoe securepassword "john.doe@example.com" "America/New_York" 1'
EXAMPLE_LIST_USER    = f'/{CMD_LIST_USER} johndoe'
EXAMPLE_MODIFY_USER  = f'/{CMD_MODIFY_USER} 1 name "Johnathon Doe" timezone "Australia/Sydney"'
EXAMPLE_DELETE_USER  = f'/{CMD_DELETE_USER} johndoe'

# Usage help for user commands
USAGE_ADD_USER =    f"/{CMD_ADD_USER} <name> <login> <password> [optional: <email> <timezone> <role>]\n" + \
                    f"example: {EXAMPLE_ADD_USER}"

USAGE_LIST_USER =   f"/{CMD_LIST_USER}  <page number> or <search term>] - list a particular page if number of users exceeds {PAGE_EVENTS} or provide a search term\n" + \
                    f"example: {EXAMPLE_LIST_USER}"
USAGE_MODIFY_USER = f"/{CMD_MODIFY_USER} <index> <attribute name1> <new attribute value1> <attribute name2> <new attribute value2> ...\n" + \
                    f"example: {EXAMPLE_MODIFY_USER}"
USAGE_DELETE_USER = f"/{CMD_DELETE_USER} <index>\n" + \
                    f"example: {EXAMPLE_DELETE_USER}"

# Usage help for client command
# Sample requests for client command
EXAMPLE_CLIENT_ON = f'/{CMD_CLIENT} on 20 "turn on client immedeately for 20 minutes"'
EXAMPLE_CLIENT_OFF = f'/{CMD_CLIENT} off 30 "turn off client after 30 minutes"'

USAGE_CLIENT = f"/{CMD_CLIENT} <on|off> [optional: minutes]\n" + \
               f"example:{EXAMPLE_CLIENT_ON}\n" + \
               f"example:{EXAMPLE_CLIENT_OFF}"

# Usage help for other commands
USAGE_INFO = f"/{CMD_INFO} - return some session info such as the chat id"

# Examples and usage for access commands
EXAMPLE_ADD_ACCESS = f'/{CMD_ADD_ACCESS} johndoe "Meeting-20251108_1300" 34tql0MN02KztivzqYF1 604800'
EXAMPLE_LIST_ACCESS = f'/{CMD_LIST_ACCESS} 1'
EXAMPLE_LIST_ACCESS_USER = f'/{CMD_LIST_ACCESS} johndoe 1'
EXAMPLE_MODIFY_ACCESS = f'/{CMD_MODIFY_ACCESS} 1 expires_at "2025-12-31T23:59:59+11:00"'
EXAMPLE_DELETE_ACCESS = f'/{CMD_DELETE_ACCESS} 1'

USAGE_ADD_ACCESS = f"/{CMD_ADD_ACCESS} <user login> <basename> <access_key> <{EXPIRE_AFTER_SECONDS}> [optional: access_type]\n" + \
                   f"example: {EXAMPLE_ADD_ACCESS}"
USAGE_LIST_ACCESS = f"/{CMD_LIST_ACCESS} [optional: <user login>] [optional: <page number> or <search term>] - for admins, filter by user login and optionally page/search; for non-admins, pagination/search only.\n" + \
                    f"example: {EXAMPLE_LIST_ACCESS}\n" + \
                    f"example: {EXAMPLE_LIST_ACCESS_USER}"
USAGE_MODIFY_ACCESS = f"/{CMD_MODIFY_ACCESS} <index or search term> <attribute name1> <new attribute value1> ...\n" + \
                      f"example: {EXAMPLE_MODIFY_ACCESS}"
USAGE_DELETE_ACCESS = f"/{CMD_DELETE_ACCESS} <index or search term>\n" + \
                      f"example: {EXAMPLE_DELETE_ACCESS}"

def parse_quoted_args(args):
    """Parse command arguments that may contain quoted strings.
    Returns a list of arguments where quoted strings are treated as single arguments."""

    result = []
    in_quotes = False
    quote_char = ""
    current_arg = []

    for arg in args:
        if not in_quotes and (arg.startswith('"') or arg.startswith("'")):
            in_quotes = True
            quote_char = arg[0]
            if arg.endswith(quote_char) and len(arg) > 1:
                # Handles cases where the argument is a single quoted string
                result.append(arg[1:-1])
                in_quotes = False
            else:
                current_arg.append(arg[1:])  # Remove starting quote
        elif in_quotes:
            if arg.endswith(quote_char):
                current_arg.append(arg[:-1])  # Remove ending quote
                result.append(" ".join(current_arg))
                in_quotes = False
                current_arg = []
            else:
                current_arg.append(arg)
        else:
            result.append(arg)

    # Handle unclosed quotes
    if in_quotes:
        result.append(" ".join(current_arg))
    
    return result
    
    # Handle unclosed quotes by joining remaining args
    if in_quotes:
        result.append(' '.join(current_arg))
    
    return result

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Sends explanation on how to use the bot."""
    await update.message.reply_text(f"Hi! Use /{CMD_ADD_EVENT} to add a new event, /{CMD_LIST_EVENT} to list events. For further commands and information use /help.")

async def list_event(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    args = parse_quoted_args(context.args)
    if len(args) > 1:
        await update.message.reply_text("Usage: " + USAGE_LIST_EVENT)
        return

    try:
        with EventAPI(SERVER_URL, SERVER_USERNAME, SERVER_PASSWORD) as event_api:
            events_list = event_api.get()
        if not events_list:
            await update.message.reply_text(f"No events found.")
            return
    except Exception as error:
        await update.message.reply_text(f"Error retrieving events: {error}")
        return

    # Filter events based on user permissions
    events_list = filter_events_by_permission(update.effective_user.id, update.effective_chat.id, events_list)

    current_page = 1
    target_indices = list(range(len(events_list))) # default traget list with all events

    if len(args) == 1:  # page or search term
        try:
            current_page = int(args[0])
        except ValueError:
            # not an integer -> search term
            # Call the find method to get the indices of the events
            try:
                target_indices = Events.find(args[0], events_list)
            except ValueError as error:
                await update.message.reply_text(f"Error: {str(error)}")
                return
            events_list = [events_list[i] for i in target_indices]  # Keep only the events at target_indices   

    total_events = len(events_list)

    start_index = (current_page - 1) * PAGE_EVENTS
    end_index = min(start_index + PAGE_EVENTS, total_events)
    events_to_display = events_list[start_index:end_index]

    # If there are no events to display for the specified page, send a message accordingly
    if not events_to_display:
        await update.message.reply_text("No events found for the specified page.")
        return

    output = f"List of {total_events} event(s) (Page {current_page}/{(total_events-1)//PAGE_EVENTS + 1}):\n"
    for i, event in enumerate(events_to_display, start=start_index):
        index = target_indices[i]
        output += f"\nEvent {index+1}:\n"

        for field in EventField:  # Iterate over EventField to maintain order
            value = event[field.value]
            # Handle fields with descriptions
            if field == EventField.TYPE and value is not None:
                from shared.events import EventType
                desc = EventType.get_description(value)
                output += f"  {field.value}: {desc} ({value})\n"
            elif field == EventField.STATUS and value is not None:
                from shared.events import EventStatus
                desc = EventStatus.get_description(value)
                output += f"  {field.value}: {desc} ({value})\n"
            else:
                output += f"  {field.value}: {value}\n"

    await update.message.reply_text(output)

async def list_access(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    args = parse_quoted_args(context.args)
    if len(args) > 2:
        await update.message.reply_text("Usage: " + USAGE_LIST_ACCESS)
        return

    try:
        with AccessAPI(SERVER_URL, SERVER_USERNAME, SERVER_PASSWORD) as access_api:
            access_list = access_api.get()
        if not access_list:
            await update.message.reply_text("No access records found.")
            return
    except Exception as error:
        await update.message.reply_text(f"Error retrieving access records: {error}")
        return

    # Optional admin user filter: first arg as user login
    remaining_arg = None
    if is_admin(update.effective_user.id) and len(args) >= 1:
        # Try resolve first arg as user login
        try:
            with UserAPI(SERVER_URL, SERVER_USERNAME, SERVER_PASSWORD) as user_api:
                users_list = user_api.get(filters=[[UserField.LOGIN.value, "=", args[0]]])
            if users_list:
                user_key = users_list[0][UserField.KEY.value]
                access_list = [rec for rec in access_list if rec.get(AccessField.USER_KEY.value) == user_key]
                # consume first arg; next (if any) is page/search
                remaining_arg = args[1] if len(args) == 2 else None
            else:
                # not a user login -> treat as single-arg page/search
                remaining_arg = args[0] if len(args) == 1 else (args[1] if len(args) == 2 else None)
        except Exception:
            remaining_arg = args[0] if len(args) >= 1 else None
    else:
        # Non-admin: permission filter to their own records only
        access_list = filter_access_by_permission(update.effective_user.id, update.effective_chat.id, access_list)
        remaining_arg = args[0] if len(args) == 1 else None

    current_page = 1
    target_indices = list(range(len(access_list)))
    if remaining_arg is not None:
        try:
            current_page = int(remaining_arg)
        except ValueError:
            # search term on any field value
            term = remaining_arg
            target_indices = []
            for i, rec in enumerate(access_list):
                if any(term.lower() in str(v).lower() for v in rec.values()):
                    target_indices.append(i)
            access_list = [access_list[i] for i in target_indices]

    total = len(access_list)
    start_index = (current_page - 1) * PAGE_ACCESS
    end_index = min(start_index + PAGE_ACCESS, total)
    to_display = access_list[start_index:end_index]
    if not to_display:
        await update.message.reply_text("No access records found for the specified page.")
        return

    from shared.access import Access
    output = f"List of {total} access record(s) (Page {current_page}/{(total-1)//PAGE_ACCESS + 1}):\n"
    for i, rec in enumerate(to_display, start=start_index):
        index = target_indices[i] if target_indices else i
        output += f"\n{index+1}. {Access.nameStr(rec)}\n"
        # Add additional details (excluding resource and access_key which are already in nameStr)
        for field in AccessField:
            key = field.value
            if key in rec and key not in [AccessField.RESOURCE.value, AccessField.ACCESS_KEY.value]:
                value = rec[key]
                # Special handling for access_type to show description
                if key == AccessField.ACCESS_TYPE.value:
                    from shared.access import AccessType
                    desc = AccessType.get_description(value)
                    value = f"{desc} ({value})"
                output += f"  {key}: {value}\n"
    await update.message.reply_text(output)

async def add_access(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    args = parse_quoted_args(context.args)
    if len(args) < 4:
        await update.message.reply_text("Usage: " + USAGE_ADD_ACCESS)
        return

    user_login = args[0]
    resource = args[1]
    access_key = args[2]
    try:
        expire_after_seconds = int(args[3])
    except ValueError:
        await update.message.reply_text(f"{EXPIRE_AFTER_SECONDS} must be a number")
        return
    access_type = None
    if len(args) > 4:
        try:
            access_type = int(args[4])
        except ValueError:
            await update.message.reply_text("access_type must be a number if provided")
            return

    try:
        # find user by login
        with UserAPI(SERVER_URL, SERVER_USERNAME, SERVER_PASSWORD) as user_api:
            user = user_api.get(filters=[[UserField.LOGIN.value, "=", user_login]])[0]
        if not user:
            await update.message.reply_text(f"User with login '{user_login}' not found.")
            return

        record = {
            AccessField.RESOURCE.value: resource,
            AccessField.ACCESS_KEY.value: access_key,
            AccessField.USER_KEY.value: user[UserField.KEY.value],
            # server computes expires_at from this
            EXPIRE_AFTER_SECONDS: expire_after_seconds
        }
        if access_type is not None:
            record[AccessField.ACCESS_TYPE.value] = access_type

        with AccessAPI(SERVER_URL, SERVER_USERNAME, SERVER_PASSWORD) as access_api:
            created = access_api.create(record)
        await update.message.reply_text(f"Created access for resource '{resource}' and user '{user_login}'")
    except Exception as error:
        await update.message.reply_text(f"Error adding access: {error}")

async def modify_access(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    args = parse_quoted_args(context.args)
    if not args:
        await update.message.reply_text("Usage: " + USAGE_MODIFY_ACCESS)
        return

    try:
        with AccessAPI(SERVER_URL, SERVER_USERNAME, SERVER_PASSWORD) as access_api:
            access_list = access_api.get()
        if not access_list:
            await update.message.reply_text("No access records found.")
            return
    except Exception as error:
        await update.message.reply_text(f"Error retrieving access records: {error}")
        return

    access_list = filter_access_by_permission(update.effective_user.id, update.effective_chat.id, access_list)

    # Determine target by index or search term
    if args[0].isdigit() and int(args[0]) <= 99:
        index = int(args[0])
        if index < 1 or index > len(access_list):
            await update.message.reply_text(f"Index {index} is out of range. Please provide a valid index.")
            return
        target_index = index - 1
    else:
        term = args[0]
        matches = []
        for i, rec in enumerate(access_list):
            if any(term.lower() in str(v).lower() for v in rec.values()):
                matches.append(i)
        if len(matches) != 1:
            await update.message.reply_text(f"Expected exactly 1 match, but found {len(matches)}. Please refine your search.")
            return
        target_index = matches[0]

    if len(args) < 3 or len(args) % 2 != 1:
        await update.message.reply_text("Usage: " + USAGE_MODIFY_ACCESS)
        return

    target = access_list[target_index]
    
    # Get the composite key values before modifying the target
    resource = target[AccessField.RESOURCE.value]
    access_key = target[AccessField.ACCESS_KEY.value]
    
    # Create update dict with the composite key
    update_dict = {
        AccessField.RESOURCE.value: resource,
        AccessField.ACCESS_KEY.value: access_key
    }
    
    # Add the fields to update
    for i in range(1, len(args), 2):
        if i + 1 >= len(args):
            break
        attribute_name = args[i]
        new_value = args[i+1]
        update_dict[attribute_name] = new_value

    try:
        with AccessAPI(SERVER_URL, SERVER_USERNAME, SERVER_PASSWORD) as access_api:
            access_api.update(update_dict)
            
        # Get the updated record to show changes
        updated_record = access_api.get(filters=[
            [AccessField.RESOURCE.value, '=', resource],
            [AccessField.ACCESS_KEY.value, '=', access_key]
        ])[0]
        
        # Format the changes for the response
        changes = []
        for key, new_value in update_dict.items():
            if key not in [AccessField.RESOURCE.value, AccessField.ACCESS_KEY.value]:
                old_value = target.get(key, 'not set')
                changes.append(f"- {key}: {old_value} → {new_value}")
        
        response = (
            f"✅ Updated access for resource '{resource}' with key '{access_key}':\n"
            f"{chr(10).join(changes)}"
        )
        await update.message.reply_text(response)
    except Exception as error:
        await update.message.reply_text(f"Error updating access: {error}")

async def delete_access(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    args = parse_quoted_args(context.args)
    if not args:
        await update.message.reply_text("Usage: " + USAGE_DELETE_ACCESS)
        return

    try:
        with AccessAPI(SERVER_URL, SERVER_USERNAME, SERVER_PASSWORD) as access_api:
            access_list = access_api.get()
        if not access_list:
            await update.message.reply_text("No access records found.")
            return
    except Exception as error:
        await update.message.reply_text(f"Error retrieving access records: {error}")
        return

    access_list = filter_access_by_permission(update.effective_user.id, update.effective_chat.id, access_list)

    if args[0].isdigit() and int(args[0]) <= 99:
        index = int(args[0])
        if index < 1 or index > len(access_list):
            await update.message.reply_text(f"Index {index} is out of range. Please provide a valid index.")
            return
        target_index = index - 1
    else:
        term = args[0]
        matches = []
        for i, rec in enumerate(access_list):
            if any(term.lower() in str(v).lower() for v in rec.values()):
                matches.append(i)
        if len(matches) != 1:
            await update.message.reply_text(f"Expected exactly 1 match, but found {len(matches)}. Please refine your search.")
            return
        target_index = matches[0]

    # Get the target access record to delete
    target = access_list[target_index]
    try:
        with AccessAPI(SERVER_URL, SERVER_USERNAME, SERVER_PASSWORD) as access_api:
            access_api.delete(
                target[AccessField.RESOURCE.value],
                target[AccessField.ACCESS_KEY.value]
            )
        await update.message.reply_text(
            f"Deleted access for resource '{target[AccessField.RESOURCE.value]}' with key '{target[AccessField.ACCESS_KEY.value]}'"
        )
    except Exception as error:
        await update.message.reply_text(f"Error deleting access: {error}")

def filter_access_by_permission(user_id, chat_id, access_list):
    # Admins: full access
    if is_admin(user_id):
        return access_list
    # Non-admin: show only entries for their own user
    try:
        current_user = get_user_by_telegram_id(chat_id)
        if not current_user:
            return []
        user_key = current_user.get(UserField.KEY.value)
        return [rec for rec in access_list if rec.get(AccessField.USER_KEY.value) == user_key]
    except Exception:
        return []

async def add_event(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    args = parse_quoted_args(context.args)
    if len(args) < 7:
        await update.message.reply_text("Usage: " + USAGE_ADD_EVENT)
        return

    # Retrieve user by login
    try:
        with UserAPI(SERVER_URL, SERVER_USERNAME, SERVER_PASSWORD) as user_api:
            user = user_api.get(filters=[[UserField.LOGIN.value,"=",args[1]]])[0] # single user expected
        if not user:
            await update.message.reply_text(f"User with login '{args[1]}' not found.")
            return
    except Exception as error:
        await update.message.reply_text(f"Error retrieving user: {error}")
        return

    # Initialize the event dictionary
    event = {}

    # Validate and parse date and time
    try:
        date = datetime.strptime(args[2], DATE_FORMAT).date()  # Parse the date
        time = datetime.strptime(args[3], TIME_FORMAT).time()  # Parse the time
        event[EventField.DTSTART.value] = datetime.combine(date, time).strftime(DATETIME_FORMAT).lower()  # Combine into dtstart
    except ValueError as e:
        await update.message.reply_text(f"Invalid date or time format: {e}")
        return

    # Set other event attributes directly
    event[EventField.TITLE.value] = args[0]
    event[EventField.TIMEZONE.value] = args[4]
    event[EventField.DURATION.value] = args[5]
    event[EventField.USER_KEY.value] = user[UserField.KEY.value]  # Set user_key from retrieved user

    # Validate id and set password and instruction
    if args[6].startswith("http"):
        event[EventField.URL.value] = args[6]
        event[EventField.ID.value] = ""
        event[EventField.PASSWORD.value] = ""
        instructionArgNo = 7  # password was skipped
    else:
        event[EventField.ID.value] = args[6]
        event[EventField.PASSWORD.value] = args[7]
        event[EventField.URL.value] = ""
        instructionArgNo = 8  # last arg is instruction (unless URL is provided)

    if (len(args) - 1) == instructionArgNo:
        event[EventField.INSTRUCTION.value] = args[instructionArgNo]

    try:
        with EventAPI(SERVER_URL, SERVER_USERNAME, SERVER_PASSWORD) as event_api:
            created_event = event_api.create(event)
        await update.message.reply_text(f"Created {Events.nameStr(created_event)}")
    except Exception as error:
        await update.message.reply_text(f"Error adding event: {error}")

async def modify_event(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    try:
        args = parse_quoted_args(context.args)
        if not args:
            await update.message.reply_text("Usage: " + USAGE_MODIFY_EVENT)
            return

        try:
            with EventAPI(SERVER_URL, SERVER_USERNAME, SERVER_PASSWORD) as event_api:
                events_list = event_api.get()
            if not events_list:
                await update.message.reply_text(f"No events found.")
                return
        except Exception as error:
            await update.message.reply_text(f"Error retrieving events: {error}")
            return

        # Filter events based on user permissions
        events_list = filter_events_by_permission(update.effective_user.id, update.effective_chat.id, events_list)

        # Determine if the first argument is an index or a search term
        if args[0].isdigit() and int(args[0]) <= 99:
            index = int(args[0])
            if index < 1 or index > len(events_list):
                await update.message.reply_text(f"Index {index} is out of range. Please provide a valid index.")
                return
            target_index = index - 1  # Adjust for 0-based index
        else:
            # Find target event to process using search term
            try:
                target_indices = Events.find(args[0], events_list)
                if len(target_indices) != 1:
                    raise ValueError(f"Expected exactly 1 match, but found {len(target_indices)}. Please refine your search.")
                target_index = target_indices[0]
            except ValueError as error:
                await update.message.reply_text(f"Error: {str(error)}")
                return

        if len(args) < 3 or len(args) % 2 != 1:
            await update.message.reply_text("Usage: " + USAGE_MODIFY_EVENT)
            return

        # Initialize variables for date and time updates
        new_date = None
        new_time = None
        target_event = events_list[target_index]
        for i in range(1, len(args), 2):
            attribute_name = args[i].lower()
            new_attribute_value = args[i + 1]

            if attribute_name == "date":
                new_date = new_attribute_value
            elif attribute_name == "time":
                new_time = new_attribute_value
            elif attribute_name not in target_event:
                await update.message.reply_text(f"Attribute '{attribute_name}' not found in event")
                return
            else:
                target_event[attribute_name] = new_attribute_value

        # Update dtstart if date or time is provided
        if new_date or new_time:
            try:
                # Parse the existing dtstart
                existing_dtstart = datetime.strptime(target_event[EventField.DTSTART.value], DATETIME_FORMAT)

                # Update the date if provided
                if new_date:
                    date_obj = datetime.strptime(new_date, DATE_FORMAT).date()
                    existing_dtstart = existing_dtstart.replace(year=date_obj.year, month=date_obj.month, day=date_obj.day)

                # Update the time if provided
                if new_time:
                    time_obj = datetime.strptime(new_time, TIME_FORMAT).time()
                    existing_dtstart = existing_dtstart.replace(hour=time_obj.hour, minute=time_obj.minute)

                # Set the updated dtstart back to the event
                target_event[EventField.DTSTART.value] = existing_dtstart.strftime(DATETIME_FORMAT)

            except ValueError as e:
                await update.message.reply_text(f"Invalid date or time format: {e}")
                return

        try:
            with EventAPI(SERVER_URL, SERVER_USERNAME, SERVER_PASSWORD) as event_api:
                event_api.update(target_event)
            await update.message.reply_text(f"Attributes successfully modified for {Events.nameStr(target_event)} with index {target_index + 1}")
        except Exception as error:
            await update.message.reply_text(f"Error updating event: {error}")

    except Exception as e:
        await update.message.reply_text(f"Error: {str(e)}")

async def delete_event(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    try:
        args = parse_quoted_args(context.args)
        if not args:
            await update.message.reply_text("Usage: " + USAGE_DELETE_EVENT)
            return

        try:
            with EventAPI(SERVER_URL, SERVER_USERNAME, SERVER_PASSWORD) as event_api:
                events_list = event_api.get()
            if not events_list:
                await update.message.reply_text(f"No events found.")
                return
        except Exception as error:
            await update.message.reply_text(f"Error retrieving events: {error}")
            return

        # Filter events based on user permissions
        events_list = filter_events_by_permission(update.effective_user.id, update.effective_chat.id, events_list)

        # Determine if the first argument is an index or a search term
        if args[0].isdigit() and int(args[0]) <= 99:
            index = int(args[0])
            if index < 1 or index > len(events_list):
                await update.message.reply_text(f"Index {index} is out of range. Please provide a valid index.")
                return
            target_index = index - 1  # Adjust for 0-based index
        else:
            # Find target event to process using search term
            try:
                target_indices = Events.find(args[0], events_list)
                if len(target_indices) != 1:
                    raise ValueError(f"Expected exactly 1 match, but found {len(target_indices)}. Please refine your search.")
                target_index = target_indices[0]
            except ValueError as error:
                await update.message.reply_text(f"Error: {str(error)}")
                return

        try:
            target_event = events_list[target_index]
            with EventAPI(SERVER_URL, SERVER_USERNAME, SERVER_PASSWORD) as event_api:
                event_api.delete(target_event[EventField.KEY.value])
            await update.message.reply_text(f"Deleted {Events.nameStr(target_event)} successfully")
        except Exception as error:
            await update.message.reply_text(f"Error deleting event: {error}")

    except Exception as e:
        await update.message.reply_text(f"Error: {str(e)}")

# User management commands
async def add_user(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    try:
        args = parse_quoted_args(context.args)
        if len(args) < 3:
            await update.message.reply_text("Usage: " + USAGE_ADD_USER)
            return

        user = {
            UserField.NAME.value: args[0],
            UserField.LOGIN.value: args[1],
            UserField.PASSWORD.value: args[2],
            UserField.EMAIL.value: args[3] if len(args) > 3 else None,
            UserField.TIMEZONE.value: args[4] if len(args) > 4 else None,
            UserField.ROLE.value: int(args[5]) if len(args) > 5 else None
        }

        # add telegram client id 
        Users.set_messenger_attribute( messenger_attribute=MessengerAttribute.TELEGRAM_CHAT_ID, user=user, value=update.message.from_user.id)
    
        with UserAPI(SERVER_URL, SERVER_USERNAME, SERVER_PASSWORD) as user_api:
            created_user = user_api.create(user)
        await update.message.reply_text(f"Created {Users.nameStr(created_user)}")
    except Exception as error:
        await update.message.reply_text(f"Error adding user: {error}")

async def modify_user(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    try:
        args = parse_quoted_args(context.args)
        if len(args) < 3 or len(args) % 2 != 1:
            await update.message.reply_text("Usage: " + USAGE_MODIFY_USER)
            return

        try:
            with UserAPI(SERVER_URL, SERVER_USERNAME, SERVER_PASSWORD) as user_api:
                user_list = user_api.get()
            if not user_list:
                await update.message.reply_text(f"No users found.")
                return        
        except Exception as error:
            await update.message.reply_text(f"Error retrieving users: {error}")
            return

        # Filter users based on user permissions
        user_list = filter_users_by_permission(update.effective_user.id, update.effective_chat.id, user_list)
        if not user_list:
            await update.message.reply_text(f"No users found that you have permission to modify.")
            return

        # Determine if the first argument is an index or a search term
        if args[0].isdigit() and int(args[0]) <= 99:
            index = int(args[0])
            if index < 1 or index > len(user_list):
                await update.message.reply_text(f"Index {index} is out of range. Please provide a valid index.")
                return
            target_index = index - 1  # Adjust for 0-based index
        else:
            # Find target event to process using search term
            try:
                target_indices = Users.find(args[0], user_list)
                if len(target_indices) != 1:
                    raise ValueError(f"Expected exactly 1 match, but found {len(target_indices)}. Please refine your search.")
                target_index = target_indices[0]
            except ValueError as error:
                await update.message.reply_text(f"Error: {str(error)}")
                return

        target_user = user_list[target_index]
        for i in range(1, len(args), 2):
            attribute_name = args[i].lower()
            new_attribute_value = args[i + 1]
            if attribute_name not in target_user:
                await update.message.reply_text(f"Attribute '{attribute_name}' not found in user")
                return
            target_user[attribute_name] = new_attribute_value

        try:
            with UserAPI(SERVER_URL, SERVER_USERNAME, SERVER_PASSWORD) as user_api:
                user_api.update(target_user)
            await update.message.reply_text(f"Attributes successfully modified for {Users.nameStr(target_user)} with index {target_index + 1}")
        except Exception as error:
            await update.message.reply_text(f"Error updating user: {error}")

    except Exception as e:
        await update.message.reply_text(f"Error: {str(e)}")

async def delete_user(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    try:
        args = parse_quoted_args(context.args)
        if len(args) != 1:
            await update.message.reply_text("Usage: " + USAGE_DELETE_USER)
            return

        try:
            with UserAPI(SERVER_URL, SERVER_USERNAME, SERVER_PASSWORD) as user_api:
                user_list = user_api.get()
            if not user_list:
                await update.message.reply_text(f"No users found.")
                return        
        except Exception as error:
            await update.message.reply_text(f"Error retrieving users: {error}")
            return

        # Filter users based on user permissions
        user_list = filter_users_by_permission(update.effective_user.id, update.effective_chat.id, user_list)
        if not user_list:
            await update.message.reply_text(f"No users found that you have permission to delete.")
            return

        # Determine if the first argument is an index or a search term
        if args[0].isdigit() and int(args[0]) <= 99:
            index = int(args[0])
            if index < 1 or index > len(user_list):
                await update.message.reply_text(f"Index {index} is out of range. Please provide a valid index.")
                return
            target_index = index - 1  # Adjust for 0-based index
        else:
            # Find target event to process using search term
            try:
                target_indices = Users.find(args[0], user_list)
                if len(target_indices) != 1:
                    raise ValueError(f"Expected exactly 1 match, but found {len(target_indices)}. Please refine your search.")
                target_index = target_indices[0]
            except ValueError as error:
                await update.message.reply_text(f"Error: {str(error)}")
                return

        target_user = user_list[target_index]
        try:
            with UserAPI(SERVER_URL, SERVER_USERNAME, SERVER_PASSWORD) as user_api:
                user_api.delete(target_user[UserField.KEY.value])
            await update.message.reply_text(f"Deleted {Users.nameStr(target_user)} with index {target_index + 1}.")
        except Exception as error:
            await update.message.reply_text(f"Error deleting user: {error}")

    except Exception as e:
        await update.message.reply_text(f"Error: {str(e)}")

async def list_user(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    args = parse_quoted_args(context.args)
    if len(args) > 1:
        await update.message.reply_text("Usage: " + USAGE_LIST_USER)
        return
    try:
        # get all users
        with UserAPI(SERVER_URL, SERVER_USERNAME, SERVER_PASSWORD) as user_api:
            users = user_api.get()
            if not users:
                await update.message.reply_text(f"No users found.")
                return
            
        # Filter users based on user permissions
        users = filter_users_by_permission(update.effective_user.id, update.effective_chat.id, users)
        if not users:
            await update.message.reply_text(f"No users found that you have permission to view.")
            return
    except Exception as error:
        await update.message.reply_text(f"Error retrieving users: {error}")
        return
    
    current_page = 1
    target_indices = list(range(len(users)))  # default target list with all users

    if len(args) == 1:  # page or search term
        try:
            current_page = int(args[0])
        except ValueError:
            # not an integer -> search term
            # Call the find method to get the indices of the users
            try:
                target_indices = Users.find(args[0], users)
            except ValueError as error:
                await update.message.reply_text(f"Error: {str(error)}")
                return
            users = [users[i] for i in target_indices]  # Keep only the users at target_indices

    total_users = len(users)

    start_index = (current_page - 1) * PAGE_USERS
    end_index = min(start_index + PAGE_USERS, total_users)
    users_to_display = users[start_index:end_index]

    # If there are no users to display for the specified page, send a message accordingly
    if not users_to_display:
        await update.message.reply_text("No users found for the specified page.")
        return

    output = f"List of {total_users} user(s) (Page {current_page}/{(total_users-1)//PAGE_USERS + 1}):\n"
    for i, user in enumerate(users_to_display, start=start_index):
        index = target_indices[i]
        output += f"\nUser {index+1}:\n"
        for field in UserField:  # Iterate over UserField to maintain order
            value = user[field.value]
            # Handle fields with descriptions
            if field == UserField.ROLE and value is not None:
                from shared.users import UserRole
                desc = UserRole.get_description(value)
                output += f"  {field.value}: {desc} ({value})\n"
            else:
                output += f"  {field.value}: {value}\n"

    await update.message.reply_text(output)

async def client_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle the /client command to control the client's on/off state."""
    if not is_admin(str(update.effective_user.id)):
        await update.message.reply_text("Error: You don't have permission to use this command.")
        return

    args = context.args
    if not args or args[0].lower() not in ['on', 'off']:
        await update.message.reply_text(f"Usage: {USAGE_CLIENT}")
        return

    action = args[0].lower()
    minutes = int(args[1]) if len(args) > 1 and args[1].isdigit() else 0
    
    try:
        with EventAPI(SERVER_URL, SERVER_USERNAME, SERVER_PASSWORD) as event_api:
            # First, check if there's an existing SYSTEM event
            system_events = event_api.get(filters=[[EventField.TYPE.value, "=", EventType.SYSTEM.value]]) 
            
            if action == 'on':
                # Get the current user's login
                current_user = get_user_by_telegram_id(update.effective_chat.id)
                if not current_user:
                    await update.message.reply_text("Error: Could not find your user account.")
                    return
                
                # Create or update SYSTEM event to turn on
                event = {
                    EventField.TITLE.value: f"System: Client Control ({current_user[UserField.LOGIN.value]})",
                    EventField.TYPE.value: EventType.SYSTEM.value,  
                    EventField.STATUS.value: EventStatus.SCHEDULED.value,  # SCHEDULED
                    EventField.DTSTART.value: datetime.now().strftime(DATETIME_FORMAT).lower(),
                    EventField.TIMEZONE.value: current_user[UserField.TIMEZONE.value],
                    EventField.DURATION.value: minutes if minutes > 0 else 60,  # Default to 1 hour if not specified
                    EventField.USER_KEY.value: current_user[UserField.KEY.value]  # Use the current user's login
                }
                
                if system_events:
                    # Update existing system event
                    event[EventField.KEY.value] = system_events[0][EventField.KEY.value]
                    event_api.update(event)
                    message = f"Updated client control: ON{f' for {minutes} minutes' if minutes > 0 else ''}"
                else:
                    # Create new system event
                    event_api.create(event)
                    message = f"Client turned ON{f' for {minutes} minutes' if minutes > 0 else ''}"
                
            else:  # action == 'off'
                if system_events:
                    if minutes > 0:
                        # Get user's timezone
                        with UserAPI(SERVER_URL, SERVER_USERNAME, SERVER_PASSWORD) as user_api:
                            current_user = user_api.get(filters=[["id", "=", update.effective_user.id]])
                            if not current_user:
                                await update.message.reply_text("Error: Could not find your user account.")
                                return
                            user_timezone = current_user[0].get(UserField.TIMEZONE.value, "UTC")
                        
                        # Update existing system event to schedule turn off
                        event = system_events[0].copy()
                        event[EventField.DTSTART.value] = datetime.now().strftime(DATETIME_FORMAT).lower()
                        event[EventField.DURATION.value] = minutes
                        event[EventField.TIMEZONE.value] = user_timezone
                        event_api.update(event)
                        message = f"Client will turn OFF in {minutes} minutes"
                    else:
                        # Turn off immediately
                        event_api.delete(system_events[0][EventField.KEY.value])
                        message = "Client turned OFF"
                else:
                    message = "Client is already OFF"
            
            await update.message.reply_text(message)
            
    except Exception as e:
        await update.message.reply_text(f"Error: {str(e)}")

async def _send_api_key_list(message, records):
    if not records:
        await message.reply_text("No API keys found.")
        return

    page = f"List of {len(records)} API key(s):"
    for index, record in enumerate(records, start=1):
        lines = [f"API key {index}:"]
        for field in ApiKeyField:
            if field == ApiKeyField.KEY_HASH or field.value not in record:
                continue
            value = record[field.value]
            if field == ApiKeyField.STATUS:
                value = f"{ApiKeyStatus.get_description(value)} ({value})"
            elif field == ApiKeyField.EXPIRES_AT and not value:
                value = "never"
            lines.append(f"  {field.value}: {value}")

        block = "\n".join(lines)
        if page and len(page) + len(block) + 2 > 4096:
            await message.reply_text(page)
            page = ""
        page = f"{page}\n\n{block}" if page else block
    await message.reply_text(page)


def _api_key_accounts(chat_id, login):
    with UserAPI(SERVER_URL, SERVER_USERNAME, SERVER_PASSWORD) as user_api:
        if login is not None:
            return user_api.get(filters=[[UserField.LOGIN.value, "=", login]])
        return _users_for_telegram_id(user_api.get(), chat_id)


async def _manage_api_keys(update, command, args):
    message = update.message
    chat = update.effective_chat
    if chat.type != "private" or chat.id != update.effective_user.id:
        await message.reply_text("Use a private chat with the bot to manage API keys.")
        return

    if command == CMD_CREATE_API_KEY:
        if len(args) not in (1, 2) or args[0] not in {scope.value for scope in ApiKeyScope}:
            await message.reply_text(USAGE_CREATE_API_KEY)
            return
        scope = args.pop(0)
    elif command == CMD_REVOKE_API_KEY:
        if len(args) not in (1, 2):
            await message.reply_text(USAGE_REVOKE_API_KEY)
            return
        key = args.pop(0)
        if not key.isascii() or not key.isalnum():
            await message.reply_text(f"Use the key from /{CMD_LIST_API_KEY}.")
            return
    elif len(args) > 1:
        await message.reply_text(USAGE_LIST_API_KEY)
        return

    login = args[0] if args else None
    if args and not is_admin(update.effective_user.id):
        await message.reply_text("Only Telegram admins can specify a login.")
        return
    try:
        accounts = await asyncio.to_thread(_api_key_accounts, chat.id, login)
    except Exception:
        logging.exception("Could not resolve the account for API key management")
        await message.reply_text("Could not retrieve the account.")
        return
    if not accounts:
        await message.reply_text("Account not found." if login else "No account is linked to this Telegram chat.")
        return
    if len(accounts) > 1:
        if is_admin(chat.id):
            await message.reply_text("Multiple accounts are linked. Specify a login.")
        else:
            await message.reply_text("Multiple accounts are linked. Ask an admin to resolve the link.")
        return

    user_key = accounts[0][UserField.KEY.value]
    try:
        with ApiKeyAPI(SERVER_URL, SERVER_USERNAME, SERVER_PASSWORD) as api:
            if command == CMD_CREATE_API_KEY:
                created = await asyncio.to_thread(api.create, user_key, scope=scope)
                await message.reply_text(
                    f"key: {created['key']}\n"
                    f"scope: {created['scope']}\n"
                    f"secret: {created['secret']}\n"
                    "Save this secret now. It will only be shown once.")
            elif command == CMD_REVOKE_API_KEY:
                await asyncio.to_thread(
                    api.update, key, {ApiKeyField.STATUS.value: ApiKeyStatus.REVOKED.value}, user_key=user_key,
                )
                await message.reply_text(f"Revoked API key {key}.")
            else:
                records = await asyncio.to_thread(api.get, filters=[[ApiKeyField.USER_KEY.value, "=", user_key]])
                await _send_api_key_list(message, records)
    except HTTPError as error:
        if (error.response.status_code in (400, 403, 404, 409)
                and error.response.headers.get("Content-Type", "").startswith("application/json")):
            await message.reply_text(error.response.json()["error"])
        else:
            await message.reply_text("The server could not complete the API key request.")
    except RequestException:
        await message.reply_text("Could not reach the API key service.")


async def create_api_key(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _manage_api_keys(update, CMD_CREATE_API_KEY, parse_quoted_args(context.args))


async def list_api_key(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _manage_api_keys(update, CMD_LIST_API_KEY, parse_quoted_args(context.args))


async def revoke_api_key(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _manage_api_keys(update, CMD_REVOKE_API_KEY, parse_quoted_args(context.args))


async def api_key_alias(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    # Telegram command entities stop at a hyphen, so match the full message text.
    command, *args = update.message.text.split()
    await _manage_api_keys(update, command[1:].replace("-", "_").lower(), parse_quoted_args(args))


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Send a message when the command /help is issued."""
    response = f"Use these commands to manage events:\n"
    response += f"{USAGE_ADD_EVENT}\n"
    response += f"{USAGE_LIST_EVENT}\n"
    response += f"{USAGE_MODIFY_EVENT}\n"
    response += f"{USAGE_DELETE_EVENT}\n"
    response += f"\n"
    response += f"Use these commands to manage users:\n"
    response += f"{USAGE_ADD_USER}\n"
    response += f"{USAGE_LIST_USER}\n"
    response += f"{USAGE_MODIFY_USER}\n"
    response += f"{USAGE_DELETE_USER}\n"
    response += f"\n"
    response += f"Use this command to control the client:\n"
    response += f"{USAGE_CLIENT}\n"
    response += f"\n"
    response += f"Use these commands to manage access:\n"
    response += f"{USAGE_ADD_ACCESS}\n"
    response += f"{USAGE_LIST_ACCESS}\n"
    response += f"{USAGE_MODIFY_ACCESS}\n"
    response += f"{USAGE_DELETE_ACCESS}\n"
    response += "\nManage your API keys in a private chat. Only admins can specify a login to select an account.\n"
    response += f"{USAGE_CREATE_API_KEY}\n{USAGE_LIST_API_KEY}\n{USAGE_REVOKE_API_KEY}\n\n"
    response += f"Other useful commands:\n"
    response += f"{USAGE_INFO}\n"
    await update.message.reply_text(response)

async def info_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Send a message when the command /info is issued."""
    chat_id = update.effective_chat.id
    response = f"Chat ID: {chat_id}"

    await update.message.reply_text(response)

async def unknown(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.message.reply_text("Invalid command. Use /help to see a list of available commands.")

# Helper function to filter events based on user permissions
def filter_events_by_permission(user_id, chat_id, events_list):
    # If user is admin, return all events
    if is_admin(user_id):
        return events_list
    
    # For non-admin users, filter events based on telegram chat ID
    filtered_events = []
    
    for event in events_list:
        try:
            # Get the user associated with this event
            user_filters = [[UserField.KEY.value, "=", event[EventField.USER_KEY.value]]]
            with UserAPI(SERVER_URL, SERVER_USERNAME, SERVER_PASSWORD) as user_api:
                user_list = user_api.get(filters=user_filters)
            
            if user_list and len(user_list) > 0:
                user = user_list[0]
                # Check if the telegram chat ID matches
                telegram_chat_id = Users.get_messenger_attribute(MessengerAttribute.TELEGRAM_CHAT_ID, user)
                if telegram_chat_id and str(telegram_chat_id) == str(chat_id):
                    filtered_events.append(event)
        except Exception as e:
            logging.error(f"Error filtering event {event.get(EventField.KEY.value, 'unknown')}: {str(e)}", exc_info=True)
    
    return filtered_events

# Helper function to filter users based on user permissions
def filter_users_by_permission(user_id, chat_id, users_list):
    # If user is admin, return all users
    if is_admin(user_id):
        return users_list
    
    return _users_for_telegram_id(users_list, chat_id)


def _users_for_telegram_id(users_list, chat_id):
    matches = []
    for user in users_list:
        if not isinstance(user.get(UserField.MESSENGER.value), str):
            continue
        telegram_chat_id = Users.get_messenger_attribute(MessengerAttribute.TELEGRAM_CHAT_ID, user)
        if telegram_chat_id and str(telegram_chat_id) == str(chat_id):
            matches.append(user)
    return matches


def get_user_by_telegram_id(telegram_id):
    """
    Retrieve a user by their Telegram chat ID by checking all users' messenger attributes.
    
    Args:
        telegram_id: The Telegram chat ID to look up
        
    Returns:
        dict: The user dictionary if found, None otherwise
    """
    if not telegram_id:
        logging.warning("get_user_by_telegram_id called with empty telegram_id")
        return None
        
    try:
        logging.debug(f"Looking up user with Telegram ID: {telegram_id}")
        with UserAPI(SERVER_URL, SERVER_USERNAME, SERVER_PASSWORD) as user_api:
            matches = _users_for_telegram_id(user_api.get(), telegram_id)
            if matches:
                return matches[0]

            logging.warning(f"No user found for Telegram ID: {telegram_id}")
            return None
            
    except Exception as e:
        logging.error(f"Error getting user by Telegram ID {telegram_id}: {str(e)}", exc_info=True)
        return None


def start_bot() -> None:
    """Start the bot."""
    # Create the Application and pass it your bot's token.
    application = Application.builder().token(TELEGRAM_BOT_TOKEN).build()

    # on different commands - answer in Telegram

    # Add the handlers for the different commands
    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler(CMD_ADD_EVENT, add_event))
    application.add_handler(CommandHandler(CMD_LIST_EVENT, list_event))
    application.add_handler(CommandHandler(CMD_MODIFY_EVENT, modify_event))
    application.add_handler(CommandHandler(CMD_DELETE_EVENT, delete_event))
    application.add_handler(CommandHandler(CMD_ADD_USER, add_user))
    application.add_handler(CommandHandler(CMD_MODIFY_USER, modify_user))
    application.add_handler(CommandHandler(CMD_DELETE_USER, delete_user))
    application.add_handler(CommandHandler(CMD_LIST_USER, list_user))
    application.add_handler(CommandHandler(CMD_HELP, help_command))
    application.add_handler(CommandHandler(CMD_INFO, info_command))
    application.add_handler(CommandHandler(CMD_CLIENT, client_command))
    application.add_handler(CommandHandler(CMD_ADD_ACCESS, add_access))
    application.add_handler(CommandHandler(CMD_LIST_ACCESS, list_access))
    application.add_handler(CommandHandler(CMD_MODIFY_ACCESS, modify_access))
    application.add_handler(CommandHandler(CMD_DELETE_ACCESS, delete_access))
    application.add_handler(CommandHandler(CMD_CREATE_API_KEY, create_api_key))
    application.add_handler(CommandHandler(CMD_LIST_API_KEY, list_api_key))
    application.add_handler(CommandHandler(CMD_REVOKE_API_KEY, revoke_api_key))
    application.add_handler(MessageHandler(
        filters.Regex(r"(?i)^/(create|list|revoke)_api-key(?:\s|$)"), api_key_alias))

    # Add handler for unknown commands (must be added after all other command handlers)
    application.add_handler(MessageHandler(filters.COMMAND, unknown))
    
    # on non command
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, unknown))

    # Run the bot until the user presses Ctrl-C
    while True:
        try:
            application.run_polling()
        except Exception as e:
            if isinstance(e, KeyboardInterrupt):
                # Exit the program if the exception is a KeyboardInterrupt
                return
            elif isinstance(e, NetworkError):
                logging.error(f"Network error: {str(e)}")
                continue
            else:
                raise e # will be caucht be exception handler and added to log

if __name__ == "__main__":
    if not (TELEGRAM_BOT_TOKEN and SERVER_URL and SERVER_USERNAME and SERVER_PASSWORD):
        print("Telegram token, server URL, username, or password is missing. No Telegram bot will be started!")
    else:
        start_bot()
