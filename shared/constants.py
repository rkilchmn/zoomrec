# because server uses sftp server, where we setup dummy user above 2000 which is the range for special accounts/automated accounts
ZOOMREC_USER = 'zoomrec'
DEFAULT_ZOOMREC_USER_GID = 1999 

# Temporal namespaces
TEMPORAL_CLIENT_NAMESPACE = 'zoomrec-client'
TEMPORAL_SERVER_NAMESPACE = 'zoomrec-server'

# date and time
DATE_FORMAT = '%d/%m/%Y'
TIME_FORMAT = '%H:%M'
DATETIME_FORMAT = DATE_FORMAT + ' ' + TIME_FORMAT
DURATION_FORMAT = '%H:%M:%S'
DATETIME_FORMAT_LOG = '[%d/%b/%Y:%H:%M:%S %z]' # Apache Common Log Format

# config directories 
CONFIG_DIR = 'config' # client/server
ARDUINO_FIRMWARE_DIR = 'config/arduino/firmware' # arduino firmware (server only)
ARDUINO_CONFIG_DIR = 'config/arduino/config' # arduino config (server only)

# data directories 
RECORDINGS_DIR = 'data/recordings' # recordings (client only)
LOG_DIR = 'data/logs' # logs (client/server)
SFTP_DATA_MOUNT_PATH = 'data/sftp-data' # mounted sftp data that can be accessed by zoomrec

# imap bot config
EMAIL_CONFIG_FILE = 'config/email_types.yaml'
VIDEO_DOWNLOAD_CONFIG_FILE = 'config/video_download.yaml' # video downloads (server only)

# Defaults for options omitted from video_download.yaml.
YTDLP_DEFAULTS = {
    "no-playlist": True,
    "format": "bv*[ext=mp4]+ba[ext=m4a]/bv*[ext=mp4]+ba[ext=mp4]/b[ext=mp4]/bv*+ba/b",
    "merge-output-format": "mp4",
    "referer": "auto",
    "sponsorblock-remove": None,
}

# automation config (client only)
AUTOMATION_DIR = 'automation' # automation (client only)
CLIENT_AUTOMATION_CONFIG_FILENAME = 'automation.yaml'
IMG_DIR = 'img' # default images for automation (client only)
AUDIO_DIR = 'config/automation/audio' # audio for automation (client only)
SCREENSHOT_DIR = 'data/logs/screenshots' # debug (client only)
AUTOMATION_VARIABLE_HOST_ENDED_MEETING = 'HOST_ENDED_MEETING'
AUTOMATION_VARIABLE_MEET_ID = 'MEET_ID'
AUTOMATION_VARIABLE_DISPLAY_NAME = 'DISPLAY_NAME'
AUTOMATION_VARIABLE_PASSWORD = 'PASSWORD'
AUTOMATION_VARIABLE_JOIN_AUDIO = 'JOIN_AUDIO'

# log file names
LOG_CLIENT_FILENAME = 'client_log.txt'
LOG_POSTPROCESS_FILENAME = 'postprocessing_log.txt'
LOG_SERVER_FILENAME = 'server_log.txt'
LOG_PERIODIC_MAINTENANCE = 'periodic_maintenance_log.txt'
LOG_IMAP_BOT_FILENAME = 'imap_bot_log.txt'
LOG_TELEGRAM_BOT_FILENAME = 'telegram_bot_log.txt'
LOG_GUNICORN_ACCESS_LOG_FILENAME = 'gunicorn_access_log.txt'
LOG_GUNICORN_ERROR_LOG_FILENAME = 'gunicorn_error_log.txt'
LOG_FORMAT = '%(asctime)s %(levelname)s %(message)s'

# sftp
SFTP_CONFIG_DIR = 'config/sftp' # sftp config (client/server)
SFTP_DATA_PATH = '/root/sftp-data' # mounted sftp data directory from host 
SFTP_ADMIN_USERNAME = 'zoomrec_admin'
SFTP_ADMIN_USER_IDENTITY_FILE = 'config/sftp/zoomrec_admin_id'    
SFTP_HOST_KEY_FILE = 'config/sftp/sftp_host_key'
SFTP_KNOWN_HOSTS_FILE = 'config/sftp/known_hosts'
SFTP_RECORDINGS_DIR = 'recordings'

# recording
VIDEO_EXTENSION = 'mp4'
MIN_FREE_DISK_SPACE = 'MIN_FREE_DISK_SPACE'
DEFAULT_MIN_FREE_DISK_SPACE = '5 GB'
DEFAULT_BASENAME_TEMPLATE = "{title}-{dtstart_instance:%Y%m%d_%H%M}"
DEFAULT_BASENAME_JOIN_TEMPLATE = "{title}-JOIN-{dtstart_instance:%Y%m%d_%H%M}"

# gunicorn api server
ZOOMREC_DB_FILENAME = 'data/zoomrec_server_db'

# debugging
DEBUG_MODULE_ZOOMREC_SERVER_APP = 'zoomrec_server_app'
DEBUG_MODULE_ZOOMREC_CLIENT = 'zoomrec_client'
DEBUG_MODULE_POSTPROCESS = 'postprocessing'
DEBUG_MODULE_IMAP_BOT = 'imap_bot'
DEBUG_MODULE_TELEGRAM_BOT = 'telegram_bot'
DEBUG_MODULE_ZOOMREC_SERVER = 'zoomrec_server'
DEBUG_MODULE_PERIODIC_MAINTENANCE = 'periodic_maintenance'

# terminal dimensions
TERMINAL_WIDTH = 85
TERMINAL_HEIGHT = 7

# intervals in seconds
INTERVAL_CHECK_NEXT_EVENT = 15
INTERVAL_CHECK_MEETING_ONGOING = 2

# arduino 
ARDUINO_CONFIG_EXTENSION = '.json'
ARDUINO_FIRMWARE_EXTENSION = '.ino.bin'

# server routes
ROUTE_EVENT = "/event"
ROUTE_EVENT_NEXT = "next"
ROUTE_USER = "/user"
ROUTE_USER_NOTIFY = "/user/notify"
ROUTE_FIRMWARE = "/firmware"
ROUTE_LOG = "/log"
ROUTE_CONFIG = "/config"
ROUTE_ACCESS = "/access"
ROUTE_API_KEY = "/api-key"
ROUTE_EXTERNAL_EVENT = "/external/event"
ROUTE_FILE = "/file"
ROUTE_LIST = "/list"

# stale event thresholds in seconds
STALE_EVENT_THRESHOLD_SECS = 60 * 60 * 2 # 2h 

# environment variables to suppress sftp user creation for debugging in non docker environment
SKIP_SFTP_USER_CREATION = 'SKIP_SFTP_USER_CREATION'

# periodic maintenance cron environment variable
PERIODIC_MAINTENANCE_CRON = 'PERIODIC_MAINTENANCE_CRON'

DEFAULT_NOTIFICATION_SUBJECT = "ZoomRec Notification"
DEFAULT_NOTIFICATION_FROM_EMAIL = 'no-reply@zoomrec-default-email.com'

# periodic maintenance
DEFAULT_PERIODIC_MAINTENANCE_CRON = "0 2 * * *"  # Daily at 2 AM UTC
