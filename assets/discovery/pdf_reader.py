"""Private PDF subprocess. Text layers only, no actions, attachments or remote URLs."""

import io
import json
import logging
import sys


def read():
    if sys.platform in {"linux", "darwin"}:
        import resource

        def cap(kind, target):
            soft, hard = resource.getrlimit(kind)
            if soft == resource.RLIM_INFINITY or soft > target:
                resource.setrlimit(kind, (target, hard))

        cap(resource.RLIMIT_CPU, 8)
        if sys.platform == "linux":
            cap(resource.RLIMIT_AS, 512 << 20)
    from pypdf import PdfReader

    logging.disable(logging.CRITICAL)
    reader = PdfReader(io.BytesIO(sys.stdin.buffer.read()), strict=True)
    if reader.is_encrypted or len(reader.pages) > 200:
        raise ValueError("unsupported PDF")
    pages = []
    total = 0
    for page in reader.pages:
        value = page.extract_text()
        total += len(value)
        if total > 200_000:
            raise ValueError("text limit exceeded")
        pages.append(value)
    print(json.dumps(pages, ensure_ascii=True))


if __name__ == "__main__":
    read()
