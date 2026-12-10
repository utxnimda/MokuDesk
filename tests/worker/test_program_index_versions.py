"""Installations stay independently launchable even when they share a version family."""
import hashlib
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from apps.features.program_index.backend import app_versions


class ProgramVersionTests(unittest.TestCase):
    def describe(self, path, **resource):
        program = {"id": hashlib.sha256(path.casefold().encode()).hexdigest(),
                   "name": "本机快捷方式", "target": path}
        with patch.object(app_versions, "_version_resource", return_value=resource):
            return app_versions.describe_installation(program)

    def info(self, version="3.10", **changes):
        return {"CompanyName": "Acme", "ProductName": "Acme Studio", "OriginalFilename": "studio.exe",
                "InternalName": "Studio", "ProductVersion": version} | changes

    def test_same_application_keeps_common_family_across_drives_versions_and_copies(self):
        a = self.describe(r"C:\Apps\Old\studio.exe", **self.info("3.9"))
        b = self.describe(r"D:\Tools\Current\studio.exe", **self.info("3.10"))
        c = self.describe(r"E:\Portable\studio.exe", **self.info("3.10.0"))
        self.assertEqual({x["familyName"] for x in (a, b, c)}, {"Acme Studio"})
        self.assertEqual(len({x["familyKey"] for x in (a, b, c)}), 1)
        self.assertLess(a["versionSort"], b["versionSort"])
        self.assertEqual(b["versionSort"], c["versionSort"])
        self.assertEqual([a["versionLabel"], b["versionLabel"]], ["3.9", "3.10"])

    def test_same_name_or_suite_does_not_merge_unrelated_executables(self):
        original = self.describe(r"C:\Apps\Acme\studio.exe", **self.info())["familyKey"]
        for path, changes in [(r"D:\Apps\studio.exe", {"CompanyName": "Other"}),
                              (r"D:\Apps\studio.exe", {"ProductName": "Other Product"}),
                              (r"C:\Apps\Acme\renderer.exe", {}),
                              (r"D:\Apps\studio.exe", {"OriginalFilename": "mini.exe"}),
                              (r"D:\Apps\studio.exe", {"InternalName": "Mini"})]:
            with self.subTest(path=path, changes=changes):
                self.assertNotEqual(self.describe(path, **self.info(**changes))["familyKey"], original)

    def test_version_in_original_filename_and_product_keeps_role_identity(self):
        def versioned(name, version):
            filename = f"{name}-v{version}.exe"
            return self.describe("D:\\Portable\\" + filename, **self.info(version,
                                 ProductName=f"Studio {version}", OriginalFilename=filename,
                                 InternalName=f"{name} {version}"))
        first = versioned("Studio", "1.2")
        self.assertEqual(first["familyName"], "Studio")
        self.assertEqual(first["familyKey"], versioned("Studio", "2.3")["familyKey"])
        self.assertNotEqual(first["familyKey"], versioned("Renderer", "2.3")["familyKey"])

    def test_vendor_helper_and_embedded_runtime_do_not_group_across_host_products(self):
        for suffix in (r"extensions\Engine\studio.exe", r"AppWebHelper.exe", r"7za.exe",
                       r"resources\app\git\cmd\git.exe", r"runtime\python.exe", "unins000.exe"):
            with self.subTest(suffix=suffix):
                a = self.describe("C:\\Apps\\Phone\\" + suffix, **self.info())
                b = self.describe("D:\\Apps\\Mail\\" + suffix, **self.info())
                self.assertNotEqual(a["familyKey"], b["familyKey"])
                self.assertEqual(a["versionLabel"], "3.10")
        no_version = self.describe(r"C:\Apps\Phone\2.1.3\resources\app\git.exe")
        self.assertEqual(no_version["versionLabel"], "")

    def test_scoped_fallback_is_specific_to_layout_and_not_plain_basename(self):
        a = self.describe(r"C:\Tools\ImageLab\1.4.2\bin\ImageLab.exe")
        b = self.describe(r"C:\Tools\ImageLab\2.0.0\bin\ImageLab.exe")
        c = self.describe(r"C:\Tools\Other\2.0.0\bin\ImageLab.exe")
        self.assertEqual(a["familyKey"], b["familyKey"])
        self.assertNotEqual(b["familyKey"], c["familyKey"])
        self.assertEqual([a["versionLabel"], b["versionLabel"]], ["1.4.2", "2.0.0"])
        generic = self.describe(r"C:\Programs\ImageLab\1.4.2\app.exe")
        later = self.describe(r"C:\Programs\ImageLab\2.1.0\app.exe")
        self.assertEqual(generic["familyKey"], later["familyKey"])
        self.assertNotEqual(generic["familyKey"], a["familyKey"])
        named = self.describe(r"D:\Portable\ImageLab-v2.3.0.exe")
        self.assertEqual(named["familyName"], "ImageLab")
        unknowns = [self.describe(path) for path in (r"C:\One\tool.exe", r"D:\Two\tool.exe",
                                                     r"D:\Downloads\3.2\tool.exe", "Microsoft.App!Main")]
        self.assertEqual(len({x["familyKey"] for x in unknowns}), 4)
        self.assertTrue(all(x["versionLabel"] == "" for x in unknowns))

    def test_prerelease_numeric_sort_and_readable_product_revision(self):
        versions = ["3.5.2-dev.1", "3.5.2-alpha1", "3.5.2-beta2", "3.5.2-rc2", "3.5.2-rc10",
                    "3.5.2", "3.5.10", "10.0.0"]
        keys = [self.describe(r"C:\Apps\studio.exe", **self.info(v))["versionSort"] for v in versions]
        self.assertEqual(keys, sorted(set(keys)))
        r = self.describe(r"C:\Apps\studio.exe", **self.info("3, 11, 6 (vendor build)"))
        self.assertEqual(r["versionLabel"], "3.11.6")
        r = self.describe(r"C:\Apps\studio.exe", **self.info("not set", FixedProduct="4.2.0.12"))
        self.assertEqual(r["versionLabel"], "4.2.0.12")

    @unittest.skipUnless(os.name == "nt", "Windows VERSIONINFO")
    def test_reads_installed_windows_executable_without_launch(self):
        exe = Path(os.environ["SystemRoot"]) / "System32" / "where.exe"
        self.assertTrue(exe.is_file())
        resource = app_versions._version_resource(str(exe))
        self.assertIn("Microsoft", resource["CompanyName"])
        self.assertIn(resource["OriginalFilename"].lower(), {"where.exe", "where.exe.mui"})
        result = app_versions.describe_installation({"id": "where", "name": "where", "target": str(exe)})
        self.assertRegex(result["versionLabel"], r"^\d+\.\d+")
