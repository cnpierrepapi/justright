"""Build both ways to carry this to another machine: dist/justright.pyz (one file to copy) and a wheel (to install).
Only source and data go in: no caches, no research files, nothing from the machine that builds it."""
import pathlib, shutil, subprocess, sys, tempfile, zipapp, zipfile
B = pathlib.Path(__file__).parents[1]; D = B / "dist"; D.mkdir(exist_ok=True)
with tempfile.TemporaryDirectory() as t:
    t = pathlib.Path(t); keep = shutil.ignore_patterns("__pycache__", "*.pyc")
    shutil.copytree(B / "justright", t / "one/justright", ignore=keep)
    zipapp.create_archive(t / "one", D / "justright.pyz", main="justright.__main__:start", compressed=True)
    shutil.copytree(B / "justright", t / "src/justright", ignore=keep)
    for f in ("pyproject.toml", "README.md"):
        shutil.copy(B / f, t / "src")
    subprocess.run([sys.executable, "-m", "pip", "wheel", "--no-deps", "--no-build-isolation", "-q", "-w", str(D), str(t / "src")], check=True)
home = pathlib.Path.home(); me = {str(home).encode(), home.as_posix().encode(), b"C:\\Users"}
for f in sorted(D.iterdir()):
    z = zipfile.ZipFile(f); names = z.namelist(); bad = [n for n in names if n.endswith(".pyc") or any(m in z.read(n) for m in me)]
    print(f"{f.name}: {f.stat().st_size // 1024} KB, {len(names)} files, anything from this machine inside: {bad or 'no'}")
    if bad:
        sys.exit(1)
