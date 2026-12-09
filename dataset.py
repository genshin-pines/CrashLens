"""List official Mini clips and download only selected RGB directories."""
import argparse
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
import io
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

    def __init__(self, seed=None, cached_tail=None):
        self.session = requests.Session()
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
                with self.session.get(URL, headers={"Range": f"bytes={start}-{end}"},
                                      timeout=(12, 22), stream=True) as response:
                    response.raise_for_status()
                    match = re.fullmatch(r"bytes (\d+)-(\d+)/(\d+)", response.headers.get("Content-Range", ""))
                    if not match or (int(match[1]), int(match[2])) != (start, end):
                        raise IOError("官方服务器未返回所请求的 ZIP 字节区间")
                    data = response.content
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
            block_size = 2**20 if start < self.size - 2**20 else 65536
            _, self.buffer = self.fetch(start, min(self.size, max(end, start + block_size)) - 1)
            self.offset = start
        self.position = end
        return self.buffer[start - self.offset:end - self.offset]


def clips(archive, variant="accident"):
    result = defaultdict(list)
    for info in archive.infolist():
        match = PATTERN.search(info.filename)
        if match and info.filename.split("/")[0].endswith(f"_{variant}"):
            owner, camera, scenario, frame = match.groups()
            result[scenario, owner, camera].append((int(frame), info))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path)
    parser.add_argument("--scenario")
    parser.add_argument("--case")
    parser.add_argument("--view", action="append", help="owner/Camera_Front")
    parser.add_argument("--variant", choices=("accident", "normal"), default="accident")
    parser.add_argument("--frame-range", nargs=2, type=int, metavar=("FIRST", "LAST"))
    parser.add_argument("--every", type=int, default=1, help="Preview only every Nth source frame")
    parser.add_argument("--index-cache", type=Path, help="Optional bytes from ZIP central directory to EOF")
    args = parser.parse_args()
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
            entries.sort(key=lambda item: item[1].header_offset)
            target = Path(__file__).parent / "data" / "input" / args.case / owner / camera / "rgb"
            target.mkdir(parents=True, exist_ok=True)
            with ZipFile(args.archive or RemoteArchive(remote)) as source:
                for frame, info in entries:
                    path = target / f"{frame:06}.jpg"
                    if path.exists() and path.stat().st_size == info.file_size:
                        if crc32(path.read_bytes()) == info.CRC:
                            continue
                    cached = target.parent / path.name
                    if cached.is_file() and cached.stat().st_size == info.file_size:
                        data = cached.read_bytes()
                        if crc32(data) == info.CRC:
                            path.write_bytes(data)
                            continue
                    path.write_bytes(source.read(info))
            print(view, len(entries))
        with ThreadPoolExecutor(max_workers=5) as pool:
            list(pool.map(extract, views))


if __name__ == "__main__":
    main()
