from __future__ import annotations

import copy
import unittest

from rpd_kernel.errors import BusinessError
from rpd_kernel.model import Project

from .helpers import load_project_data


class ValidationTests(unittest.TestCase):
    def test_missing_field_reports_business_code_and_path(self):
        data = load_project_data()
        del data["teeth"][0]["crown_height_um"]
        with self.assertRaises(BusinessError) as caught:
            Project.from_dict(data)
        self.assertEqual(caught.exception.code, "E_MISSING_FIELD")
        self.assertEqual(caught.exception.path, "$.teeth[0].crown_height_um")

    def test_missing_component_reference_reports_business_code_and_path(self):
        data = load_project_data()
        data["edges"][0]["to"] = "T-DOES-NOT-EXIST"
        with self.assertRaises(BusinessError) as caught:
            Project.from_dict(data)
        self.assertEqual(caught.exception.code, "E_UNKNOWN_REF")
        self.assertEqual(caught.exception.path, "$.edges[0].to")
        self.assertEqual(caught.exception.detail["ref"], "T-DOES-NOT-EXIST")

    def test_out_of_range_geometry_is_rejected(self):
        data = load_project_data()
        data["teeth"][0]["surface_profiles"][0]["stations"][0]["radius_um"] = 10
        with self.assertRaises(BusinessError) as caught:
            Project.from_dict(data)
        self.assertEqual(caught.exception.code, "E_PARAM_OUT_OF_RANGE")
        self.assertEqual(
            caught.exception.path,
            "$.teeth[0].surface_profiles[0].stations[0].radius_um",
        )

    def test_out_of_range_component_state_is_rejected(self):
        data = load_project_data()
        clasp_index = next(
            index
            for index, component in enumerate(data["components"])
            if component["kind"] == "clasp"
        )
        data["components"][clasp_index]["state"]["arm_length_um"] = 99
        with self.assertRaises(BusinessError) as caught:
            Project.from_dict(data)
        self.assertEqual(caught.exception.code, "E_PARAM_OUT_OF_RANGE")
        self.assertIn(".state.arm_length_um", caught.exception.path)

    def test_unknown_operation_target_is_project_error(self):
        data = load_project_data()
        data["operations"][0]["target"] = "B-MISSING"
        with self.assertRaises(BusinessError) as caught:
            Project.from_dict(data)
        self.assertEqual(caught.exception.code, "E_UNKNOWN_REF")
        self.assertEqual(caught.exception.path, "$.operations[0].target")

    def test_invalid_insertion_direction_is_rejected(self):
        data = load_project_data()
        data["insertion_direction"]["vector"] = [0, 0, 0]
        with self.assertRaises(BusinessError) as caught:
            Project.from_dict(data)
        self.assertEqual(caught.exception.code, "E_INVALID_INSERTION_DIRECTION")

    def test_duplicate_global_ids_are_rejected(self):
        data = load_project_data()
        data["components"][0]["id"] = data["teeth"][0]["id"]
        with self.assertRaises(BusinessError) as caught:
            Project.from_dict(data)
        self.assertEqual(caught.exception.code, "E_DUPLICATE_ID")

    def test_parser_does_not_mutate_input_dictionary(self):
        data = load_project_data()
        before = copy.deepcopy(data)
        Project.from_dict(data)
        self.assertEqual(data, before)


if __name__ == "__main__":
    unittest.main()
