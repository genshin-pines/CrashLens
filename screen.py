"""Save aligned preview frames from Mini scenarios for manual evidence screening."""
import argparse
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
import struct
from zipfile import ZipFile, ZIP_DEFLATED, ZIP_STORED
import zlib

import cv2
import numpy as np

from dataset import RemoteArchive, clips
from ingest import ROOT, write_image

OWNERS = ("infrastructure", "ego_vehicle_behind", "other_vehicle_behind",
          "ego_vehicle", "other_vehicle")


def read_frame(source, info):
    # Use the already-read central directory. Each worker fetches only its JPEG byte ranges.
    source.seek(info.header_offset)
    header = source.read(30)
    if header[:4] != b"PK\x03\x04":
        raise ValueError(f"Invalid ZIP member: {info.filename}")
    lengths = struct.unpack_from("<HH", header, 26)
    source.seek(sum(lengths), 1)
    blob = source.read(info.compress_size)
    if info.compress_type == ZIP_DEFLATED:
        blob = zlib.decompress(blob, -15)
    elif info.compress_type != ZIP_STORED:
        raise ValueError(f"Unexpected ZIP compression for {info.filename}")
    if zlib.crc32(blob) != info.CRC:
        raise ValueError(f"CRC mismatch: {info.filename}")
    return cv2.imdecode(np.frombuffer(blob, np.uint8), cv2.IMREAD_COLOR)


def screen(index, scenario, dest, samples):
    paths = {owner: dict(index.get((scenario, owner, "Camera_Front"), [])) for owner in OWNERS}
    paths = {owner: entries for owner, entries in paths.items() if entries}
    common = sorted(set.intersection(*(set(entries) for entries in paths.values())))
    # Begin with an approach frame and put more samples near the end of the event.
    selected = [common[round((len(common)-1)*frac)] for frac in samples]
    rows = []
    source = RemoteArchive()
    for owner, entries in paths.items():
        tiles = []
        for frame_id in selected:
            frame = read_frame(source, entries[frame_id])
            write_image(dest / scenario / owner / f"{frame_id:06}.jpg", frame)
            tile = cv2.resize(frame, (320, 180), interpolation=cv2.INTER_AREA)
            cv2.putText(tile, f"{owner} / {frame_id}", (7, 21),
                        cv2.FONT_HERSHEY_SIMPLEX, .48, (0, 255, 255), 1)
            tiles.append(tile)
        rows.append(np.hstack(tiles))
    write_image(dest / f"{scenario}.jpg", np.vstack(rows))
    print(scenario, "sampled frames", selected, flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scenario", nargs="+")
    args = parser.parse_args()
    with ZipFile(RemoteArchive()) as archive:
        index = clips(archive)
    target = ROOT / "data" / "screening"
    proportions = (.18, .4, .58, .72, .84, .94, 1.0)
    with ThreadPoolExecutor(max_workers=5) as workers:
        results = [workers.submit(screen, index, scenario, target, proportions)
                   for scenario in args.scenario]
        for scenario, task in zip(args.scenario, results):
            try:
                task.result()
            except (OSError, ValueError, KeyError) as error:
                print(scenario, error, flush=True)


if __name__ == "__main__":
    main()
