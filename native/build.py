"""Build the 32-bit ReFrame DirectInput DLL from the pinned upstream sources."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from xml.etree import ElementTree

HERE = Path(__file__).resolve().parent
REMOTE = "https://github.com/HaiKamDesu/BBCF-Improvement-Mod.git"
REVISION = "87439d1f3c7418bec0d3144990fe8acded3347e1"
PATCH = HERE / "ReFrame-v9.0.1.patch"
PATCH_SHA256 = "b0cd017a5ee7e29a5e8128d5b0c3fd9834494b39affa5c70a27a3e6354cda467"
# Only the files needed by this build. Keep paths relative for rc.exe and Wine.
RESOURCES = {
    "Localization.csv": "resource/localization/Localization.csv",
    "Logo_Oceanya.png": "resource/branding/Logo_Oceanya.png",
    "Logo_Laboratories.png": "resource/branding/Logo_Laboratories.png",
    "Logo_O_Centered.png": "resource/branding/Logo_O_Centered.png",
    "ReplayDb_Logo.png": "resource/branding/ReplayDb_Logo.png",
    "settings.ini": "resource/settings.ini",
    "palettes.ini": "resource/palettes.ini",
    "effect_palette_map": "resource/effect_palette_map.bin",
    "BBCFIMUpdater.exe": "../BBCFIMUpdater.exe",
    "replayai_train.py": "resource/replayai/replayai_train.py",
    "replayai_eval.py": "tools/replayai_eval.py",
    "replayai_scorecard.py": "tools/replayai_scorecard.py",
    "replayai_routes.py": "tools/replayai_routes.py",
    "replayai_pickscore.py": "tools/replayai_pickscore.py",
    "replayai_stepedges.py": "tools/replayai_stepedges.py",
}
PATHS = [
    "BBCF_IM.vcxproj", "LICENSE", "src", "export", "resource/BBCFIM.ico",
    "depends/detour", "depends/directx_sdk/Include", "depends/directx_sdk/Lib/x86",
    "depends/imgui", "depends/miniaudio", "depends/miniz", "depends/winhttpclient",
    "depends/steam_api/public/steam/*.h", "depends/steam_api/redistributable_bin/steam_api.lib",
] + [p for p in RESOURCES.values() if not p.startswith("../")]


def check(condition, message):
    if not condition:
        raise ValueError(message)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def run(args, cwd, **kwargs):
    return subprocess.run(args, cwd=cwd, check=True, **kwargs)


def prepare(work, upstream):
    patch = PATCH.read_bytes().replace(b"\r\n", b"\n")
    check(sha(patch) == PATCH_SHA256, f"Unexpected patch SHA-256: {sha(patch)}")
    (work / "changes.patch").write_bytes(patch)
    src = work / "mod"
    git = ["git", "-c", "core.autocrlf=false", "-c", "core.eol=lf"]
    if upstream:
        # A disposable checkout. Never reset, build in or patch the user's tree.
        run(git + ["clone", "--quiet", "--no-checkout", "--shared",
                   str(upstream.resolve()), "mod"], work)
    else:
        # Fetch the pinned tree first, then request only the selected blobs.
        run(git + ["init", "--quiet", "mod"], work)
        run(git + ["remote", "add", "origin", REMOTE], src)
        run(git + ["config", "remote.origin.promisor", "true"], src)
        run(git + ["config", "remote.origin.partialclonefilter", "blob:none"], src)
        run(git + ["fetch", "--quiet", "--no-tags", "--depth=1", "--filter=blob:none",
                   "origin", REVISION], src)
        # A plain restore can make one HTTPS round trip per missing blob.
        # Request this exact subset in a single pack before the checkout.
        roots = [name.split("/*", 1)[0] for name in PATHS]
        tree = run(git + ["ls-tree", "-r", "-z", REVISION, "--"] + roots, src,
                   stdout=subprocess.PIPE).stdout
        blobs = set()
        for row in tree.rstrip(b"\0").split(b"\0"):
            meta, path = row.split(b"\t", 1)
            if path.startswith(b"depends/steam_api/public/steam/") and not path.endswith(b".h"):
                continue
            blobs.add(meta.split()[-1])
        run(git + ["fetch", "--quiet", "--no-tags", "--no-write-fetch-head",
                   "--filter=blob:none", "--stdin", "origin"], src,
            input=b"\n".join(sorted(blobs)) + b"\n")
    run(git + ["cat-file", "-e", REVISION + "^{commit}"], src)
    run(git + ["restore", "--source=" + REVISION, "--staged", "--worktree", "--"] + PATHS, src)
    apply = git + ["apply", "--whitespace=nowarn", "--index"]
    run(apply + ["--check", "../changes.patch"], src)
    run(apply + ["../changes.patch"], src)
    project = ElementTree.parse(src / "BBCF_IM.vcxproj")
    sources = [node.attrib["Include"].replace("\\", "/")
               for node in project.findall(".//{*}ClCompile[@Include]")]
    check(len(sources) == len(set(sources)) == 316, "Unexpected Win32 compile list")
    for path in sources + [p for p in PATHS if "*" not in p]:
        check((src / path).exists(), f"Missing upstream input: {path}")
    manifest = json.loads((HERE / "resource-hashes.json").read_text("utf-8"))
    actual = {name: sha((src / path).read_bytes())
              for name, path in RESOURCES.items() if not path.startswith("../")}
    check(manifest == actual, "Resource hashes differ from the pinned build")
    stamp = int(os.environ.get("SOURCE_DATE_EPOCH", datetime.now(timezone.utc).timestamp()))
    timestamp = datetime.fromtimestamp(stamp, timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    (src / "src/Core/BuildInfo.autogen.h").write_text(
        '#pragma once\n#define BUILD_GIT_HASH "' + REVISION[:8] + '"\n'
        '#define BUILD_GIT_DIRTY 1\n#define BUILD_TIMESTAMP "' + timestamp + '"\n',
        encoding="ascii")
    print("Checked upstream, patch, 316 compilation units and 14 static resources.", flush=True)
    return src, sources


def paths(sdk):
    includes = ["crt/include", "sdk/include/ucrt", "sdk/include/shared",
                "sdk/include/um", "sdk/include/winrt"]
    libraries = ["crt/lib/x86", "sdk/lib/um/x86", "sdk/lib/ucrt/x86"]
    for name in includes + libraries:
        check((sdk / name).is_dir(), f"Missing SDK directory: {sdk / name}")
    return includes, libraries


def tool(name, cross):
    if not cross:
        return [name + ".exe"]
    env = {"cl": "MSCL", "link": "MSLINK"}[name]
    exe = os.environ.get(env)
    check(exe and Path(exe).is_file(), f"Set {env} to the path to {name}.exe")
    return [os.environ.get("WINE", "wine64"), str(Path(exe).resolve())]


def resources(src, sdk):
    def rc(name, content):
        (src / (name + ".rc")).write_text(content, encoding="ascii")
        args = ["llvm-rc", "/no-preprocess"] if sdk else ["rc.exe", "/nologo"]
        run(args + ["/fo", "../" + name + ".res", name + ".rc"], src)

    rc("icon", 'IDI_ICON1 ICON "resource/BBCFIM.ico"\n')
    common = ("/nologo /std:c++14 /MT /O2 /EHsc /utf-8 /GS /Zc:__cplusplus /W3 "
              "/DWIN32 /DNDEBUG /D_WINDOWS /D_CRT_SECURE_NO_WARNINGS /DUNICODE /D_UNICODE").split()
    linking = ("/out:../BBCFIMUpdater.exe /nologo /machine:x86 /subsystem:windows "
               "/manifest:embed /opt:ref /opt:icf").split()
    if sdk:
        inc, lib = paths(sdk)
        compiler = ["clang", "--driver-mode=cl", "--target=i686-pc-windows-msvc"]
        common += ["/imsvc" + str(sdk / name) for name in inc]
        common += ["/clang:-fms-compatibility-version=19.44", "/clang:-Wno-nonportable-include-path"]
        linker = ["lld-link", "/timestamp:" + os.environ.get("SOURCE_DATE_EPOCH", "1798609204")]
        linking += ["/libpath:" + str(sdk / name) for name in lib]
    else:
        compiler = tool("cl", False)
        linker = tool("link", False)
    run(compiler + common + ["/Fo../updater.obj", "/c", "src/BBCFIMUpdater/BBCFIMUpdater.cpp"], src)
    run(linker + linking + ["../updater.obj", "../icon.res"] +
        "kernel32.lib user32.lib shell32.lib advapi32.lib ole32.lib oleaut32.lib uuid.lib".split(), src)
    # RC.EXE may retain literal quotes around a name. Upstream's EmbeddedResources
    # looks up both conventions. LLVM RC accepts the bare dotted resource names.
    def identifier(name):
        return name if sdk else '"' + name + '"'
    rc("bundle", "".join(f'{identifier(k)} RCDATA "{v}"\n' for k, v in RESOURCES.items()))


def compile_main(src, sources, sdk, jobs):
    compiler, linker = tool("cl", sdk), tool("link", sdk)
    options = (HERE / "compile.rsp").read_text("ascii").split()
    linking = (HERE / "link.rsp").read_text("ascii").split()
    if sdk:
        inc, lib = paths(sdk)
        def win(name):
            return os.path.relpath(sdk / name, src).replace("/", "\\")
        options += ["/I" + win(name) for name in inc]
        linking += ["/LIBPATH:" + win(name) for name in lib]
    obj = src.parent / "obj"
    obj.mkdir()
    def build(item):
        index, source = item
        out = f"..\\obj\\{index:03d}.obj"
        # A Wine helper can outlive the first compiler process and keep a pipe
        # open. Use per-file logs so one worker is enough for a cold start.
        log = obj / f"{index:03d}.log"
        with log.open("wb") as output:
            result = subprocess.run(compiler + options + ["/c", source.replace("/", "\\"), "/Fo" + out],
                                    cwd=src, stdout=output, stderr=subprocess.STDOUT)
        if result.returncode or not (obj / f"{index:03d}.obj").is_file():
            sys.stderr.buffer.write(log.read_bytes())
            raise ValueError("Compilation failed: " + source)
        return out
    print(f"Building x86 Release ({jobs} workers)...", flush=True)
    objects = []
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        results = [pool.submit(build, item) for item in enumerate(sources)]
        try:
            for index, result in enumerate(results, 1):
                objects.append(result.result())
                if index % 40 == 0:
                    print(f"{index}/{len(sources)} compiled", flush=True)
        except BaseException:
            for future in results:
                future.cancel()
            raise
    (src / "objects.rsp").write_text("\n".join(objects) + "\n", encoding="ascii")
    run(linker + linking + ["@objects.rsp"], src)


def verify(src, dll):
    import pefile
    data = dll.read_bytes()
    pe = pefile.PE(data=data)
    check(pe.FILE_HEADER.Machine == 0x14c and pe.FILE_HEADER.Characteristics & 0x2000
          and pe.OPTIONAL_HEADER.Magic == 0x10b and pe.OPTIONAL_HEADER.AddressOfEntryPoint,
          "Not a Win32 DLL")
    symbols = pe.DIRECTORY_ENTRY_EXPORT.symbols
    check(len(symbols) == 1 and symbols[0].name == b"DirectInput8Create" and not symbols[0].forwarder,
          "Wrong DirectInput exports")
    expected = {k.upper(): sha((src / path).read_bytes()) for k, path in RESOURCES.items()}
    found = {}
    for kind in pe.DIRECTORY_ENTRY_RESOURCE.entries:
        if kind.id != 10:
            continue
        for resource in kind.directory.entries:
            name = str(resource.name).strip('"').upper()
            check(name not in found and len(resource.directory.entries) == 1,
                  "Duplicate resource: " + name)
            info = resource.directory.entries[0].data.struct
            found[name] = sha(pe.get_data(info.OffsetToData, info.Size))
    check(found == expected, "Linked RCDATA differs from the 15 build inputs")
    for key in (b"BBSCAN1", b"BBSCAN2", b"BBPROBE1", b"BBTRAIN1", b"BBPAIR 3", b"ReFrame-Progress-v2",
                "BBCF_IM_REVIEW_STREAM".encode("utf-16le"), "BBCF_IM_REVIEW_MANUAL".encode("utf-16le")):
        check(key in data, "Missing review protocol " + repr(key))
    return dict(upstream=REVISION, patch_sha256=PATCH_SHA256, dll_sha256=sha(data), resources=found)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--upstream", type=Path, help="Local Git clone containing the pinned commit")
    p.add_argument("--output", type=Path, default=HERE / "out")
    p.add_argument("--prepare-only", action="store_true", help="Verify sources without compiling")
    p.add_argument("--cross", type=Path, metavar="SDK", help="Linux only: xwin SDK root")
    p.add_argument("-j", "--jobs", type=int, default=4)
    args = p.parse_args()
    check(1 <= args.jobs <= 64, "Use 1 to 64 compilation workers")
    if not args.prepare_only:
        check(bool(args.cross) == (os.name != "nt"), "Use Windows, or provide --cross SDK on Linux")
        import pefile  # Check availability before starting a lengthy build.
        if not args.cross:
            check(os.environ.get("VSCMD_ARG_TGT_ARCH", "x86").lower() == "x86"
                  and all(shutil.which(name) for name in ("cl.exe", "link.exe", "rc.exe")),
                  "Launch the x86 Native Tools Command Prompt for VS 2022")
    out = args.output.resolve()
    check(not (out / "BBCF.exe").exists(), "Choose a build directory outside the game")
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out, prefix=".rf-") as temp:
        work = Path(temp)
        src, sources = prepare(work, args.upstream)
        if args.prepare_only:
            return
        sdk = args.cross.resolve() if args.cross else None
        resources(src, sdk)
        compile_main(src, sources, sdk, args.jobs)
        report = verify(src, work / "dinput8.dll")
        (work / "resources.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        for name in ("dinput8.pdb", "dinput8.dll", "resources.json"):
            os.replace(work / name, out / name)
        print(out / "dinput8.dll", report["dll_sha256"])


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, ImportError, subprocess.CalledProcessError) as problem:
        sys.exit(f"Build failed: {problem}")
