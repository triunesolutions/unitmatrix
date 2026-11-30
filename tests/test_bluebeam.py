import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from core.bluebeam import (_associated_bluebeam, find_bluebeam_executable,
                           open_tagged_pdf_in_bluebeam, save_tagged_pdf)


class BluebeamOpenTests(unittest.TestCase):
    def test_generated_pdf_bytes_are_saved_exactly(self):
        with tempfile.TemporaryDirectory(prefix="Unit Matrix ") as directory:
            expected = b"generated tagged PDF bytes"
            path = save_tagged_pdf(expected, directory)
            self.assertEqual(path.suffix, ".pdf")
            self.assertEqual(path.read_bytes(), expected)
            self.assertIn("Unit Matrix", str(path))

    def test_launch_passes_generated_path_as_single_argument_without_shell(self):
        with tempfile.TemporaryDirectory(prefix="Unit Matrix ") as directory:
            root = Path(directory)
            executable = root / "Bluebeam Revu" / "Revu.exe"
            executable.parent.mkdir()
            executable.write_bytes(b"test executable placeholder")
            pdf = save_tagged_pdf(b"final exported pdf", root / "generated files")
            process = Mock()
            self.assertTrue(open_tagged_pdf_in_bluebeam(pdf, executable, process))
            args, kwargs = process.call_args
            self.assertEqual(args[0], [str(executable), str(pdf.resolve())])
            self.assertFalse(kwargs["shell"])

    def test_association_fallback_accepts_only_revu_executable(self):
        available = lambda path: True
        bluebeam = _associated_bluebeam(
            '"C:\\Program Files\\Bluebeam Software\\Revu.exe" "%1"', available)
        self.assertEqual(bluebeam, Path("C:/Program Files/Bluebeam Software/Revu.exe"))
        self.assertIsNone(_associated_bluebeam('"C:\\Program Files\\Reader\\Reader.exe" "%1"',
                                               available))
        self.assertIsNone(_associated_bluebeam('"C:\\Program Files\\Bluebeam\\helper.exe" "%1"',
                                               available))
        self.assertIsNone(_associated_bluebeam('"C:\\Program Files\\Bluebeam\\Revu.exe" "%1"',
                                               lambda path: False))

    def test_non_windows_does_not_offer_a_local_executable(self):
        self.assertIsNone(find_bluebeam_executable(platform_name="linux", env={}))

    def test_ui_opens_saved_tagged_pdf_only_after_click_and_keeps_download(self):
        source = (Path(__file__).parents[1] / "app.py").read_text(encoding="utf-8")
        self.assertIn('open_col.button("Open Tagged PDF in Bluebeam"', source)
        self.assertIn("open_tagged_pdf_in_bluebeam(st.session_state.tagged_pdf_path)", source)
        self.assertIn("save_tagged_pdf(st.session_state.tagged_pdf)", source)
        self.assertIn('download_col.download_button("Download tagged PDF", st.session_state.tagged_pdf',
                      source)
        self.assertNotIn("open_tagged_pdf_in_bluebeam(pdf)", source)


if __name__ == "__main__":
    unittest.main()
