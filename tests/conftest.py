import sys
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))

_FIXTURES = ["mushroom.stl", "box_with_pocket.stl", "capsule_split.stl"]
if not all((HERE / "fixtures" / f).exists() for f in _FIXTURES):
    from make_fixtures import main
    main()
