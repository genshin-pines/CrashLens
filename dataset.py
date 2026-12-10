"""List official Mini clips and download only selected RGB directories."""
import argparse
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
import io
import json
from pathlib import Path
import re
from zlib import crc32
from zipfile import ZipFile

import requests

URL = ("https://drive.usercontent.google.com/download?"
       "id=1NXC_-zTWFdHj-30g3zSUfNFMp4Mk_7Hh&export=download&confirm=t")
PATTERN = re.compile(r"/(infrastructure|ego_vehicle(?:_behind)?|other_vehicle(?:_behind)?)/"
                     r"(Camera_\w+)/(\w+)/[^/]+_(\d+)\.jpg$")


class RemoteArchive(io.RawIOBase):
    """Seekable range reader with bounded readahead for contiguous image entries."""

    def __init__(self, seed=None, cached_tail=None, url=URL):
        self.session = requests.Session()
        self.url = seed.url if seed else url
        self.size = seed.size if seed else self.fetch(0, 0)[0]
        self.tail = seed.tail if seed else {}
        self.cached_tail = seed.cached_tail if seed else cached_tail
        self.position = 0
        self.offset = -1
        self.buffer = b""

    def fetch(self, start, end):
        key = (start, end)
        if hasattr(self, "tail") and key in self.tail:
            return self.size, self.tail[key]
        for attempt in range(3):
            try:
                with self.session.get(self.url, headers={"Range": f"bytes={start}-{end}"},
                                      timeout=(12, 22), stream=True) as response:
                    response.raise_for_status()
                    match = re.fullmatch(r"bytes (\d+)-(\d+)/(\d+)", response.headers.get("Content-Range", ""))
                    if not match or (int(match[1]), int(match[2])) != (start, end):
                        raise IOError("官方服务器未返回所请求的 ZIP 字节区间")
                    data = response.content
                    if len(data) != end - start + 1:
                        raise IOError("Incomplete ZIP byte range")
                    size = int(match[3])
                    if hasattr(self, "tail") and end == size - 1:
                        self.tail[key] = data
                    return size, data
            except requests.RequestException:
                if attempt == 2:
                    raise

    def tell(self):
        return self.position

    def seekable(self):
        return True

    def seek(self, offset, whence=0):
        self.position = (0, self.position, self.size)[whence] + offset
        return self.position

    def read(self, size=-1):
        start = self.position
        end = min(self.size, start + size) if size >= 0 else self.size
        if end <= start:
            return b""
        if self.cached_tail is not None and start >= self.size - len(self.cached_tail):
            self.position = end
            base = self.size - len(self.cached_tail)
            return self.cached_tail[start - base:end - base]
        if not (self.offset <= start and end <= self.offset + len(self.buffer)):
            block_size = 8 * 2**20 if start < self.size - 8 * 2**20 else 65536
            # ZIP metadata reads usually stop just before the end record.
            # Cache that tail once so each extraction worker can reuse it.
            stop = min(self.size, max(end, start + block_size))
            if self.size - stop < 65536:
                stop = self.size
            _, self.buffer = self.fetch(start, stop - 1)
            self.offset = start
        self.position = end
        return self.buffer[start - self.offset:end - self.offset]


def clips(archive, variant="accident", branch=None):
    result = defaultdict(list)
    for info in archive.infolist():
        match = PATTERN.search(info.filename)
        folder = info.filename.split("/")[0]
        if match and (folder == branch if branch else folder.endswith(f"_{variant}")):
            owner, camera, scenario, frame = match.groups()
            result[scenario, owner, camera].append((int(frame), info))
    return result


def extract_frames(source, entries, target):
    target.mkdir(parents=True, exist_ok=True)
    for frame, info in sorted(entries, key=lambda item: item[1].header_offset):
        path = target / f"{frame:06}.jpg"
        for cached in (path, target.parent / path.name):
            if cached.is_file() and cached.stat().st_size == info.file_size:
                data = cached.read_bytes()
                if crc32(data) == info.CRC:
                    if cached != path:
                        path.write_bytes(data)
                    break
        else:
            path.write_bytes(source.read(info))


def fetch_manifest(manifest, archive_path=None, selected=()):
    """Verify exact branch and common frame coverage before copying RGB."""
    root = Path(__file__).resolve().parent
    cases = [row for row in manifest["cases"] if not selected or row["case_id"] in selected]
    if selected and set(selected) != {row["case_id"] for row in cases}:
        raise ValueError("Unknown case ID")
    archive_ids = sorted({row["archive"] for row in cases})
    if archive_path and len(archive_ids) != 1:
        raise ValueError("Select cases from one archive when using --archive")
    for archive_id in archive_ids:
        url = manifest["archives"][archive_id]["url"]
        remote = None if archive_path else RemoteArchive(url=url)
        with ZipFile(archive_path or remote) as directory:
            subset = [row for row in cases if row["archive"] == archive_id]
            indices = {branch: clips(directory, branch=branch)
                       for branch in {row["branch"] for row in subset}}
            jobs = []
            for row in subset:
                case = row["case_id"]
                if not re.fullmatch(r"case\d+", case):
                    raise ValueError(f"Invalid case ID: {case}")
                first, last = row["common_frames"]
                for camera, view in row["cameras"].items():
                    owner, camera_folder = view.split("/")
                    entries = [(frame, info) for frame, info in
                               indices[row["branch"]][row["scene"], owner, camera_folder]
                               if first <= frame <= last]
                    if sorted(frame for frame, _ in entries) != list(range(first, last + 1)):
                        raise ValueError(f"{case}/{camera}: missing or duplicated archive frames")
                    target = root / "data" / "input" / case / owner / camera_folder / "rgb"
                    jobs.append((case, camera, entries, target))

            def extract(batch):
                source_path = archive_path or RemoteArchive(remote)
                try:
                    with ZipFile(source_path) as source:
                        for case, camera, entries, target in batch:
                            extract_frames(source, entries, target)
                            print(case, camera, len(entries), flush=True)
                finally:
                    if not archive_path:
                        source_path.close()

            workers = min(6, len(jobs))
            if workers:
                batches = [jobs[i::workers] for i in range(workers)]
                with ThreadPoolExecutor(max_workers=workers) as pool:
                    list(pool.map(extract, batches))


def main():

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path)
    parser.add_argument("--manifest", type=Path)
    parser.add_argument("--select", action="append", default=[], help="Case from the manifest; repeatable")
    parser.add_argument("--scenario")
    parser.add_argument("--case")
    parser.add_argument("--view", action="append", help="owner/Camera_Front")
    parser.add_argument("--variant", choices=("accident", "normal"), default="accident")
    parser.add_argument("--frame-range", nargs=2, type=int, metavar=("FIRST", "LAST"))
    parser.add_argument("--every", type=int, default=1, help="Preview only every Nth source frame")
    parser.add_argument("--index-cache", type=Path, help="Optional bytes from ZIP central directory to EOF")
    args = parser.parse_args()
    if args.manifest:
        with args.manifest.open(encoding="utf-8-sig") as source:
            fetch_manifest(json.load(source), args.archive, args.select)
        return
    if args.select:
        parser.error("--select requires --manifest")
    if args.every < 1:
        parser.error("--every must be positive")
    cached = args.index_cache.read_bytes() if args.index_cache else None
    remote = None if args.archive else RemoteArchive(cached_tail=cached)
    with ZipFile(args.archive or remote) as archive:
        index = clips(archive, args.variant)
        if not args.scenario:
            for scenario in sorted({key[0] for key in index}):
                print(scenario, sorted({(owner, view, len(index[scenario, owner, view]))
                                        for name, owner, view in index if name == scenario
                                        and view == "Camera_Front"}))
            return
        if not args.case or not re.fullmatch(r"case\d+", args.case):
            parser.error("--case requires a neutral ID such as case01")
        views = args.view or [f"{owner}/Camera_Front" for owner in (
            "infrastructure", "ego_vehicle", "other_vehicle", "ego_vehicle_behind", "other_vehicle_behind")]
        def extract(view):
            owner, camera = view.split("/")
            entries = sorted(index[args.scenario, owner, camera])
            if args.frame_range:
                first, last = args.frame_range
                entries = [(frame, info) for frame, info in entries if first <= frame <= last]
            entries = entries[::args.every]
            target = Path(__file__).parent / "data" / "input" / args.case / owner / camera / "rgb"
            with ZipFile(args.archive or RemoteArchive(remote)) as source:
                extract_frames(source, entries, target)
            print(view, len(entries))
        with ThreadPoolExecutor(max_workers=5) as pool:
            list(pool.map(extract, views))


if __name__ == "__main__":
    main()
