import sys

if sys.argv[1:3] == ["--engine", "deepsky"]:
    from simplestax.engines.deepsky import main

    raise SystemExit(main(sys.argv[3:]))

if sys.argv[1:3] == ["--engine", "finish"]:
    from simplestax.engines.finish import main

    raise SystemExit(main(sys.argv[3:]))

if sys.argv[1:3] == ["--engine", "linear-prep"]:
    from simplestax.engines.linear_prep import main

    raise SystemExit(main(sys.argv[3:]))

if sys.argv[1:3] == ["--engine", "planetary"]:
    from simplestax.engines.planetary import main

    raise SystemExit(main(sys.argv[3:]))

if sys.argv[1:3] == ["--engine", "planetary-extract"]:
    from simplestax.engines.planetary import main_extract

    raise SystemExit(main_extract(sys.argv[3:]))

if sys.argv[1:3] == ["--engine", "lunar_hdr"]:
    from simplestax.engines.lunar_hdr import main

    raise SystemExit(main(sys.argv[3:]))

if sys.argv[1:3] == ["--engine", "pss-install"]:
    from simplestax.engines.planetary import main

    raise SystemExit(main([], installing=True))

from simplestax.app import main  # noqa: E402

raise SystemExit(main())
