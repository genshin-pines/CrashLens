"""Optional offline review for synchronized benchmark clips."""
from dashboard_results import ROOT, expanded_cases, read
from threading import Lock

_analysis_lock = Lock()


def analyze_case(case):
    from run import run_team
    spec = expanded_cases(ROOT)[case]
    views = {c: dict(kind="fixed" if c == "roadside" else "dashcam",
                     path=f"data/input/{case}/{folder}/rgb")
             for c, folder in spec["cameras"].items()}
    manifest = dict(case_id=case, fps=spec["fps"], mode="synchronized",
                    baseline_camera="roadside", views=views)
    target = ROOT / "data/review_cache" / case
    with _analysis_lock:
        if not all((target / file).is_file() for file in ("run_metrics.json", "tracks.jsonl", "matches.json")):
            run_team(manifest, target, False, False)
        return read(target / "run_metrics.json")


if __name__ == "__main__":
    import sys
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cases", nargs="*")
    parser.add_argument("--all", action="store_true", help="Precompute all benchmark cases with local frames")
    args = parser.parse_args()
    manifest = expanded_cases(ROOT)
    if not args.all and not args.cases:
        parser.error("Supply case IDs or --all")
    failed = []
    for case in (manifest if args.all else args.cases):
        try:
            analyze_case(case)
        except (OSError, ValueError, RuntimeError, KeyError) as exc:
            print(case, str(exc), file=sys.stderr)
            failed.append(case)
    sys.exit(bool(failed))
