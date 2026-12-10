import multiprocessing
import sys


def _run_module() -> int:
    """`<exe> -m splitmold.core.x args...`: what `python -m` does, for the packaged app,
    which has no python to call. The pipeline starts its workers this way."""
    import runpy
    module = sys.argv[2]
    sys.argv = [module, *sys.argv[3:]]
    try:
        runpy.run_module(module, run_name="__main__", alter_sys=True)
    except SystemExit as e:
        return e.code if isinstance(e.code, int) else (0 if e.code is None else 1)
    return 0


if __name__ == "__main__":
    multiprocessing.freeze_support()      # process pools inside a packaged worker
    if len(sys.argv) > 2 and sys.argv[1] == "-m":
        sys.exit(_run_module())
    from splitmold.cli import main
    sys.exit(main())
