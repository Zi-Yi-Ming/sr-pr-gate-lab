import argparse
import unittest


class CLIArgumentTests(unittest.TestCase):
    def test_accepts_explicit_model_and_preserves_default_port(self):
        parser = argparse.ArgumentParser()
        parser.add_argument("--port", default=8080, type=int)
        parser.add_argument("--model", required=True)
        options = parser.parse_args(["--model", "local-model"])
        self.assertEqual((options.model, options.port), ("local-model", 8080))
