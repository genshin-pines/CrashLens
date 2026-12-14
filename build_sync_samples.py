"""Materialise the hidden-offset sample clips and input manifests."""
import argparse
import json
from pathlib import Path
import shutil

from ingest import ROOT


def load_reference(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def source_folder(reference, camera):
    value = Path(reference["source_paths"][camera])
    return value if value.is_absolute() else ROOT / value


def build(reference_path, manifests_dir):
    reference = load_reference(reference_path)
    sample_id = reference["sample_id"]
    fps = reference["fps"]
    baseline = reference["baseline_camera"]
    crops = reference["crops"]
    offsets = reference["true_offset_s"]
    mode = reference["manifest_mode"]
    manual = reference.get("manual_offsets_s") or {}
    target_root = ROOT / "data" / "team" / "sync_samples" / sample_id
    views = {}
    baseline_start = crops[baseline]["source_start_frame"]
    for camera, crop in crops.items():
        start = crop["source_start_frame"]
        end = crop["source_end_frame"]
        expected = (start - baseline_start) / fps
        if abs(offsets[camera] - expected) > 1e-6:
            raise ValueError(f"{sample_id} has inconsistent offset for {camera}")
        folder = source_folder(reference, camera)
        target_folder = target_root / camera / "rgb"
        target_folder.mkdir(parents=True, exist_ok=True)
        count = end - start + 1
        if count <= 0:
            raise ValueError(f"Invalid crop for {sample_id} {camera}")
        for index in range(count):
            source = folder / f"{start + index:06}.jpg"
            if not source.is_file():
                raise FileNotFoundError(f"Missing source frame {source}")
            shutil.copyfile(source, target_folder / f"{index + 1:06}.jpg")
        kind = reference.get("view_kinds", {}).get(camera)
        view = {"kind": kind, "path": target_root.relative_to(ROOT).as_posix() +
                f"/{camera}/rgb"}
        if camera in manual:
            view["offset_s"] = manual[camera]
        views[camera] = view
        print(f"{sample_id}: {camera} {count} frames "
              f"(source {start}-{end}, expected offset {expected:+.1f}s)")
    if mode == "manual":
        missing = [camera for camera in crops if camera != baseline and camera not in manual]
        if missing:
            raise ValueError(f"{sample_id} mode=manual lacks offsets for {missing}")
    manifest = {
        "schema_version": 1,
        "case_id": reference["source_case"],
        "sample_id": sample_id,
        "baseline_camera": baseline,
        "fps": fps,
        "mode": mode,
        "views": views,
    }
    config = reference.get("manifest_config", {})
    for key in ("track", "sync", "match"):
        if key in config:
            manifest[key] = config[key]
    manifest_path = manifests_dir / f"{sample_id}.json"
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
                             encoding="utf-8")
    print(f"{sample_id}: wrote {manifest_path.relative_to(ROOT).as_posix()}")
    return manifest_path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--references", default="data/ground_truth/sync_samples",
                        help="Directory with hidden-offset sample reference JSON files")
    parser.add_argument("--manifests", default="samples/sync",
                        help="Directory for generated input manifests")
    args = parser.parse_args()
    references_dir = Path(args.references)
    if not references_dir.is_absolute():
        references_dir = ROOT / references_dir
    manifests_dir = Path(args.manifests)
    if not manifests_dir.is_absolute():
        manifests_dir = ROOT / manifests_dir
    paths = sorted(references_dir.glob("*.json"))
    if not paths:
        raise SystemExit(f"No sample references in {references_dir}")
    for path in paths:
        build(path, manifests_dir)
    print(f"Built {len(paths)} samples")


if __name__ == "__main__":
    main()
