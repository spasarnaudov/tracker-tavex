# Export every variable from the project's .env file, if it exists.
# Meant to be sourced, not executed directly.
#
# Usage: source "$PROJECT_DIR/scripts/lib/load_env.sh"

ENV_FILE="$PROJECT_DIR/.env"

if [[ -f "$ENV_FILE" ]]; then
    set -a
    # shellcheck disable=SC1090
    source "$ENV_FILE"
    set +a
fi
