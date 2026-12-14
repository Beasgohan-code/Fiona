"""Registry of command words used to keep prefix-free commands out of wizards."""

_COMMANDS = set()


def register_commands(commands):
    if isinstance(commands, str):
        commands = (commands,)
    for command in commands or ():
        if isinstance(command, str) and command:
            _COMMANDS.add(command.casefold())


def is_plain_command(text):
    parts = str(text or "").strip().split(maxsplit=1)
    if not parts:
        return False
    token = parts[0].split("@", 1)[0].casefold()
    return token in _COMMANDS
