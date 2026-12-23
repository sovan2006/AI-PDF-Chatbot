import os
import resource
import sys

MAX_FILE_BYTES = 64 * 1024 * 1024
MAX_ADDRESS_SPACE = 1_500_000_000


def apply_limit(kind: int, maximum: int) -> None:
    _, hard = resource.getrlimit(kind)

    limit = maximum if hard == resource.RLIM_INFINITY else min(maximum, hard)

    resource.setrlimit(kind, (limit, limit))


def main(args: list[str]) -> None:
    if len(args) < 2:
        raise SystemExit(2)

    timeout = int(args[0])
    command = args[1:]

    if not 1 <= timeout <= 90:
        raise SystemExit(2)

    if not os.path.isabs(command[0]):
        raise SystemExit(2)

    apply_limit(resource.RLIMIT_CPU, timeout + 1)
    apply_limit(resource.RLIMIT_FSIZE, MAX_FILE_BYTES)
    apply_limit(resource.RLIMIT_CORE, 0)

    if sys.platform.startswith("linux"):
        apply_limit(
            resource.RLIMIT_AS,
            MAX_ADDRESS_SPACE,
        )

    os.execv(command[0], command)


if __name__ == "__main__":
    main(sys.argv[1:])
