"""Power conversion preserves direction/zero and rejects invalid factors."""
import importlib.util
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location("power_scaling_test", Path(__file__).parents[1] / "custom_components/haeo_dispatch/power_scaling.py")
scaling = importlib.util.module_from_spec(spec)
spec.loader.exec_module(scaling)


class ScalingTests(unittest.TestCase):
    def test_signed_conversion_and_identity(self):
        self.assertEqual(scaling.convert_power(4000,0.95),3800)
        self.assertAlmostEqual(scaling.convert_power(-4000,0.95),-4210.526315789474)
        self.assertEqual(scaling.convert_power(0,0.5),0)
        self.assertEqual(scaling.convert_power(-4000,1),-4000)

    def test_invalid_factors_never_change_direction_or_silently_pass(self):
        for value in (0,-1,0.49,1.01,float('nan'),float('inf'),'invalid'):
            with self.subTest(value=value),self.assertRaises((ValueError,TypeError)):
                scaling.convert_power(4000,value)
        for watts in (float('nan'),float('inf')):
            with self.assertRaises(ValueError):
                scaling.convert_power(watts,1)
