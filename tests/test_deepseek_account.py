"""Run the Node bridge offline with a fake Harness in an isolated APPDATA."""

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest


NODE = shutil.which("node")
SCRIPT = Path(__file__).resolve().parents[1] / "labbrief/notifications/deepseek_account.mjs"

CORDIS = """
const mode = process.env.TEST_MODE;
// A live handle keeps Node running even after the stream has yielded finish.
const stuck = () => new Promise(() => setTimeout(() => process.exit(98), 1200));
exports.Context = class Context {
  async plugin() {}
  fiber = { dispose: async () => { if (mode === 'dispose') await stuck(); } };
  llm = { async *stream({signal, system, messages}) {
    try {
      yield { type: 'text-delta', text: '{"note":"导读' };
      yield { type: 'text-delta', text: '内容"}' };
      if (mode === 'error') throw new Error(system + JSON.stringify(messages));
      if (mode === 'timeout') {
        await new Promise((resolve, reject) => {
          const timer = setTimeout(() => process.exit(98), 1200);
          signal.addEventListener('abort', () => {
            clearTimeout(timer);
            reject(new Error(system + JSON.stringify(messages)));
          }, {once: true});
        });
      }
      if (mode !== 'no-finish')
        yield {type: 'finish', reason: {kind: mode === 'truncated' ? 'max-tokens' : 'stop'}};
    } finally {
      if (mode === 'iterator') await stuck();
    }
  } };
};
"""


@unittest.skipUnless(NODE, "Node.js is not installed")
class DeepSeekAccountTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.home = Path(tmp.name).resolve()
        modules = cls.home / "npm/node_modules/@deepseek-ai/dsh/node_modules/@deepseek-ai"
        for name in ("cordis", "dsh-credentials-local", "dsh-authorization", "dsh-deepseek-account",
                     "dsh-llm", "dsh-llm-deepseek-account"):
            package = modules / name
            package.mkdir(parents=True)
            (package / "index.js").write_text(CORDIS if name == "cordis" else "module.exports = {};", "utf8")
        cls.script = cls.home / SCRIPT.name
        source = SCRIPT.read_text("utf8")
        # Only shorten the production deadlines. Never patch the stream or completion checks.
        source = re.sub(r"\b110_?000\b", "250", source)
        source = re.sub(r"\b1_?500\b", "60", source)
        cls.script.write_text(source, "utf8")

    def bridge(self, mode):
        env = {k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR") if k in os.environ}
        env.update(APPDATA=str(self.home), HOME=str(self.home), USERPROFILE=str(self.home), TEST_MODE=mode)
        result = subprocess.run(
            [NODE, str(self.script)], cwd=self.home, env=env, capture_output=True, timeout=5,
            input=json.dumps({"system": "private-system", "content": "private-input"}), encoding="utf8",
        )
        self.assertNotEqual(result.returncode, 98, "Bridge did not terminate before the fake watchdog")
        self.assertNotIn("private-", result.stderr + result.stdout)
        self.assertNotIn("导读", result.stderr)
        self.assertIn("LBDS first-text ", result.stderr)
        return result

    def test_complete_response_survives_stalled_cleanup(self):
        for mode in ("normal", "iterator", "dispose"):
            with self.subTest(mode=mode):
                result = self.bridge(mode)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout.strip(), '{"note":"导读内容"}')
                self.assertIn("LBDS complete ", result.stderr)

    def test_well_formed_text_without_normal_finish_is_rejected(self):
        for mode in ("truncated", "no-finish"):
            with self.subTest(mode=mode):
                result = self.bridge(mode)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(result.stdout, "")
                self.assertNotIn("LBDS complete ", result.stderr)

    def test_timeout_or_provider_error_does_not_leak_partial_output_or_exception(self):
        for mode in ("timeout", "error"):
            with self.subTest(mode=mode):
                result = self.bridge(mode)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(result.stdout, "")
