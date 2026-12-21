"""Optional local page rendering for explicitly trusted catalog files only."""

import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from evalcore.approval import require


def render(path, image):
    def call(args):
        try:
            subprocess.run(
                args,
                timeout=60,
                check=True,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except (subprocess.SubprocessError, OSError) as ex:
            raise ValueError("Sayfalar oluşturulamadı. PNG önizleme verin.") from ex

    converter = shutil.which("pdftoppm")
    require(converter, "pdftoppm bulunamadı. PNG önizleme verin.")
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        source = root / ("input" + path.suffix.lower())
        shutil.copyfile(path, source)
        if source.suffix != ".pdf":
            office = (
                shutil.which("soffice")
                or "/Applications/LibreOffice.app/Contents/MacOS/soffice"
            )
            require(
                Path(office).is_file(), "LibreOffice bulunamadı. PNG önizleme verin."
            )
            call(
                [
                    office,
                    "-env:UserInstallation=" + (root / "profile").as_uri(),
                    "--headless",
                    "--norestore",
                    "--convert-to",
                    "pdf",
                    "--outdir",
                    tmp,
                    str(source),
                ]
            )
        call(
            [
                converter,
                "-png",
                "-scale-to",
                "1500",
                "-l",
                "31",
                str(root / "input.pdf"),
                str(root / "page"),
            ]
        )
        pages = sorted(
            root.glob("page-*.png"), key=lambda f: int(f.stem.split("-")[-1])
        )
        require(0 < len(pages) <= 30, "Bir dosyada 1–30 sayfa gerekir.")
        return [image(f) for f in pages]
