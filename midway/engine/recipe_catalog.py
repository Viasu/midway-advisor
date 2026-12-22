"""Local item-catalog coverage report, using item names rather than inferred recipes."""
import argparse
import json
from pathlib import Path

from .recipes import default_recipe_graph, load_recipe_profile, recipe_coverage


def main(argv=None):
    parser = argparse.ArgumentParser(description="检查已有装备名称及本地配方证据覆盖")
    parser.add_argument("--seed", type=Path, default=Path(__file__).resolve().parents[2] / "seed.json")
    parser.add_argument("--profile", type=Path)
    args = parser.parse_args(argv)
    snapshot = json.loads(args.seed.read_text(encoding="utf8"))
    names = {name for hero in snapshot["heroes"].values()
             for provider in hero.values() for name in provider.get("items", {})}
    graph = load_recipe_profile(args.profile) if args.profile else default_recipe_graph()
    print(json.dumps(recipe_coverage(graph, names), indent=2))


if __name__ == "__main__":
    main()
