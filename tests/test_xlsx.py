"""Verify the dependency-free XLSX reader."""

from __future__ import annotations

import tempfile
import unittest
import zipfile
from pathlib import Path

from groundwater_audit.io import read_workbook


WORKBOOK = """<?xml version="1.0" encoding="UTF-8"?>
<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"
 xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">
 <sheets><sheet name="台账" sheetId="1" r:id="rId1"/></sheets>
</workbook>
"""

RELS = """<?xml version="1.0" encoding="UTF-8"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
 <Relationship Id="rId1" Target="worksheets/sheet1.xml"
  Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet"/>
</Relationships>
"""

SHEET = """<?xml version="1.0" encoding="UTF-8"?>
<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">
 <sheetData>
  <row r="1">
   <c r="A1" t="inlineStr"><is><t>季度</t></is></c>
   <c r="B1" t="inlineStr"><is><t>含水层</t></is></c>
   <c r="C1" t="inlineStr"><is><t>井号</t></is></c>
   <c r="D1" t="inlineStr"><is><t>过标标记</t></is></c>
  </row>
  <row r="2">
   <c r="A2" t="inlineStr"><is><t>2026Q1</t></is></c>
   <c r="B2" t="inlineStr"><is><t>A</t></is></c>
   <c r="C2" t="inlineStr"><is><t>W1</t></is></c>
   <c r="D2"><v>1</v></c>
  </row>
 </sheetData>
</worksheet>
"""


class XlsxReaderTests(unittest.TestCase):
    def test_minimal_xlsx_without_openpyxl(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "ledger.xlsx"
            with zipfile.ZipFile(path, "w") as archive:
                archive.writestr("xl/workbook.xml", WORKBOOK)
                archive.writestr("xl/_rels/workbook.xml.rels", RELS)
                archive.writestr("xl/worksheets/sheet1.xml", SHEET)
            sheets = read_workbook(path)
            self.assertEqual(len(sheets), 1)
            name, frame = sheets[0]
            self.assertEqual(name, "台账")
            self.assertEqual(list(frame.columns), ["季度", "含水层", "井号", "过标标记"])
            self.assertEqual(frame.iloc[0]["井号"], "W1")
            self.assertEqual(float(frame.iloc[0]["过标标记"]), 1.0)


if __name__ == "__main__":
    unittest.main()
