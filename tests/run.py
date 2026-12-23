"""Run the tests in background Blender, all versions at the same time.

    python tests/run.py                  every installed Blender from 4.2 on
    python tests/run.py 5.1 5.2          only these versions
    python tests/run.py --plugin PATH    test another copy of the plugin
    python tests/run.py -k transfer      only tests with "transfer" in their name

Blender starts with factory settings and nothing is saved, so your own setup is not touched.
Blender is looked up in the default Windows folder; set BLENDER to use another executable.
"""

import argparse
import glob
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
BLENDER_GLOB = r"C:\Program Files\Blender Foundation\Blender *\blender.exe"
MIN_VERSION = (4, 2)
TIMEOUT = 300


def find_blenders(versions):
    if path := os.environ.get("BLENDER"):
        return {"BLENDER": path}
    found = {}
    for path in glob.glob(BLENDER_GLOB):
        if match := re.search(r"Blender (\d+)\.(\d+)", path):
            found[tuple(map(int, match.groups()))] = path
    if missing := [v for v in versions if tuple(map(int, v.split("."))) not in found]:
        sys.exit("Blender not found: " + ", ".join(missing))
    return {
        "{}.{}".format(*version): path
        for version, path in sorted(found.items())
        if ("{}.{}".format(*version) in versions if versions else version >= MIN_VERSION)
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("versions", nargs="*")
    parser.add_argument("--plugin", default=os.path.dirname(HERE))
    parser.add_argument("-k", dest="pattern", default="")
    args = parser.parse_args()

    blenders = find_blenders(args.versions)
    if not blenders:
        sys.exit("No Blender found, set the BLENDER environment variable")

    script = os.path.join(HERE, "test_plugin.py")
    processes = {
        name: subprocess.Popen(
            [path, "--background", "--factory-startup", "--python-exit-code", "1", "--python", script]
            + ["--", os.path.abspath(args.plugin), args.pattern],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
        )
        for name, path in blenders.items()
    }

    failed = False
    for name, process in processes.items():
        try:
            output, _ = process.communicate(timeout=TIMEOUT)
        except subprocess.TimeoutExpired:
            process.kill()
            output, _ = process.communicate()
        output = output.decode("utf-8", "replace")
        summary = re.search(r"^Ran \d+ tests? in .*$", output, re.M)
        ok = process.returncode == 0 and summary is not None
        failed |= not ok
        print("{:8} {}  {}".format(name, "ok    " if ok else "FAILED", summary.group(0) if summary else "did not finish"), flush=True)
        if not ok:
            sys.stdout.buffer.write(output.encode(sys.stdout.encoding or "utf-8", "replace"))
            sys.stdout.flush()
    sys.exit(failed)


if __name__ == "__main__":
    main()
