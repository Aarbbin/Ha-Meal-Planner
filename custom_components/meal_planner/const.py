"""Constants for Meal Planner."""

DOMAIN = "meal_planner"
STORAGE_KEY = "meal_planner"
STORAGE_VERSION = 1

MEAL_TYPES = ["breakfast", "lunch", "dinner"]
DEFAULT_MEAL_TYPE = "dinner"

CONF_AI_TASK_ENTITY = "ai_task_entity"
CONF_RESET_DAY = "reset_day"
CONF_RESET_TIME = "reset_time"
WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
DEFAULT_RESET_DAY = "sunday"
DEFAULT_RESET_TIME = "17:00:00"

STATUS_PLANNING = "planning"
STATUS_PLANNED = "planned"
EVENT_WEEK_RESET = "meal_planner_week_reset"

SIGNAL_UPDATED = f"{DOMAIN}_updated"

RECIPE_FIELDS = (
    "name",
    "meal_type",
    "image",
    "description",
    "prep_time",
    "total_time",
    "servings",
    "tags",
    "source",
    "source_url",
    "ingredients",
    "steps",
    "favourite",
)
