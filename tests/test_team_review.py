import contextlib
import hashlib
import io
from pathlib import Path
import queue
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen

SCRIPTS = Path(__file__).resolve().parents[1] / "plugins/blue-harness/scripts"
sys.path.insert(0, str(SCRIPTS))
import team_review


class BrowserDecisionTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.path = self.root/"comparison.html"
        self.diff = b'<p>approved comparison</p>'
        self.path.write_bytes(self.diff)
        self.proposal = dict(path=str(self.path),html_sha256=hashlib.sha256(self.diff).hexdigest(),digest="proposal-key",
                             manual_only=False,targets={})

    def start(self, **options):
        urls = queue.Queue()
        self.result = []
        with patch.object(team_review.webbrowser, "open", side_effect=urls.put), contextlib.redirect_stdout(io.StringIO()):
            thread = threading.Thread(target=lambda: self.result.append(team_review.decision(self.proposal, **options)), daemon=True)
            thread.start()
            url = urls.get(timeout=3)
        self.token = urlsplit(url).path.strip("/")
        self.url = url
        self.origin = url.rsplit("/",1)[0]
        self.thread = thread

    def submit(self, choice, note, *, origin=None, token=None):
        data = urlencode(dict(choice=choice, note=note, token=self.token if token is None else token)).encode()
        request = Request(self.url,data=data,headers={"Origin":self.origin if origin is None else origin})
        with urlopen(request,timeout=3) as response:
            return response.status

    def test_reading_does_not_approve_and_choice_is_bound_to_local_review(self):
        self.start()
        self.assertIn('value="apply"', urlopen(self.url,timeout=3).read().decode())
        self.path.write_text("changed after opening")
        self.assertEqual(urlopen(self.url+"/diff",timeout=3).read(),self.diff)
        for kwargs, status in (({"origin":"http://elsewhere.invalid"},403), ({"token":"old"},400)):
            with self.assertRaises(HTTPError) as error:
                self.submit("apply","확인",**kwargs)
            self.assertEqual(error.exception.code,status)
        self.assertEqual(self.result,[])
        self.assertEqual(self.submit("apply","시안 검토 완료"),200)
        self.thread.join(3)
        self.assertEqual(self.result[0]["choice"],"apply")
        self.assertEqual(self.result[0]["note"],"시안 검토 완료")

    def test_manual_copy_is_verifiable_and_only_defer_is_enabled(self):
        content = b"binary-before"
        sha = hashlib.sha256(content).hexdigest()
        self.proposal.update(manual_only=True, targets={"sample.bin":{"before":sha, "after":sha}})
        for side in ("before","after"):
            (self.root/side).mkdir()
            (self.root/side/"sample.bin").write_bytes(content)
        self.start()
        page = urlopen(self.url,timeout=3).read().decode()
        self.assertNotIn('value="apply"',page)
        self.assertIn("before/sample.bin",page)
        with urlopen(self.url+"/before/sample.bin",timeout=3) as file:
            self.assertEqual(file.read(),content)
            self.assertEqual(file.headers["Content-Disposition"],"attachment")
        (self.root/"after/sample.bin").write_text("changed")
        with self.assertRaises(HTTPError) as changed:
            urlopen(self.url+"/after/sample.bin",timeout=3)
        self.assertEqual(changed.exception.code,409)
        with self.assertRaises(HTTPError) as invalid:
            self.submit("apply","확인")
        self.assertEqual(invalid.exception.code,400)
        self.assertEqual(self.submit("defer","팀 도구에서 확인"),200)
        self.thread.join(3)
        self.assertEqual(self.result[0]["choice"],"defer")

    def test_pull_request_handoff_requires_diff_view_and_cannot_write(self):
        self.start(pull_request=True)
        page = urlopen(self.url, timeout=3).read().decode()
        self.assertIn('value="handoff"', page)
        self.assertNotIn('value="apply"', page)
        with self.assertRaises(HTTPError) as early:
            self.submit("handoff", "PR 인계")
        self.assertEqual(early.exception.code, 409)
        self.assertEqual(urlopen(self.url + "/diff", timeout=3).read(), self.diff)
        with self.assertRaises(HTTPError) as invalid:
            self.submit("apply", "승인")
        self.assertEqual(invalid.exception.code, 400)
        self.assertEqual(self.submit("handoff", "PR에서 팀 검토"), 200)
        self.thread.join(3)
        self.assertEqual(self.result[0]["choice"], "handoff")

    def test_altered_proposal_fails_before_opening_browser(self):
        self.path.write_text("different")
        with patch.object(team_review.webbrowser,"open") as open_browser:
            with self.assertRaisesRegex(ValueError,"저장된 판"):
                team_review.decision(self.proposal)
            open_browser.assert_not_called()
