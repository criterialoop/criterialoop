# Login shells reset PATH in /etc/profile. Keep both CLI agents on the image venv.
if [ -x /opt/evalcore-py/bin/python3 ]; then
    case "$PATH" in
        /opt/evalcore-py/bin:*) ;;
        *) export PATH="/opt/evalcore-py/bin:$PATH" ;;
    esac
fi
