import unittest
from unittest.mock import patch

import httpx

from app.services import github_issues
from app.services.github_issues import IssueError, create_issue, status

CONF = {"github_issue_token": "ghp_secret", "github_issue_repo": "me/repo", "github_issue_labels": "bug, 来自网页 ,"}


def mock_client(handler):
    return patch("app.services.github_issues.http_client", return_value=httpx.Client(transport=httpx.MockTransport(handler)))


class GitHubIssueTests(unittest.TestCase):
    def test_posts_issue_with_bearer_token_and_labels(self):
        seen = []

        def handle(request):
            seen.append(request)
            return httpx.Response(201, json={"number": 7, "html_url": "https://github.com/me/repo/issues/7", "title": "t"})

        with mock_client(handle):
            out = create_issue(CONF, "  标题  ", "正文")
        req = seen[0]
        self.assertEqual(str(req.url), "https://api.github.com/repos/me/repo/issues")
        self.assertEqual(req.headers["authorization"], "Bearer ghp_secret")
        import json
        self.assertEqual(json.loads(req.content), {"title": "标题", "body": "正文", "labels": ["bug", "来自网页"]})
        self.assertEqual(out, {"number": 7, "url": "https://github.com/me/repo/issues/7", "title": "t"})

    def test_missing_token_or_bad_repo_or_empty_title_never_calls_github(self):
        with mock_client(lambda r: self.fail("must not call GitHub")):
            for conf, title, code in [
                ({**CONF, "github_issue_token": ""}, "t", 409),
                ({**CONF, "github_issue_repo": "not a repo"}, "t", 409),
                ({**CONF, "github_issue_repo": "a/b/../c"}, "t", 409),
                (CONF, "   ", 422),
            ]:
                with self.assertRaises(IssueError) as ctx:
                    create_issue(conf, title, "")
                self.assertEqual(ctx.exception.status, code)

    def test_repo_accepts_pasted_url(self):
        self.assertEqual(status({**CONF, "github_issue_repo": "https://github.com/me/repo/"}), {"configured": True, "repo": "me/repo"})
        self.assertFalse(status({**CONF, "github_issue_token": " "})["configured"])

    def test_github_errors_become_actionable_messages(self):
        cases = {401: "Token 无效", 404: "没有权限", 410: "关闭了 Issues", 422: "拒绝"}
        for code, expect in cases.items():
            with mock_client(lambda r, c=code: httpx.Response(c, json={"message": "x"})):
                with self.assertRaises(IssueError) as ctx:
                    create_issue(CONF, "t", "")
            self.assertIn(expect, str(ctx.exception))
        with mock_client(lambda r: httpx.Response(403, json={"message": "API rate limit exceeded"})):
            with self.assertRaises(IssueError) as ctx:
                create_issue(CONF, "t", "")
        self.assertIn("限流", str(ctx.exception))

    def test_network_failure_never_leaks_token(self):
        def boom(request):
            raise httpx.ConnectError("down ghp_secret")

        with mock_client(boom):
            with self.assertRaises(IssueError) as ctx:
                create_issue(CONF, "t", "")
        self.assertNotIn("ghp_secret", str(ctx.exception))

    def test_oversize_title_and_body_are_truncated(self):
        sent = []

        def handle(request):
            import json
            sent.append(json.loads(request.content))
            return httpx.Response(201, json={"number": 1, "html_url": "u", "title": "t"})

        with mock_client(handle):
            create_issue(CONF, "x" * 999, "y" * 99999)
        self.assertEqual(len(sent[0]["title"]), github_issues.TITLE_MAX)
        self.assertEqual(len(sent[0]["body"]), github_issues.BODY_MAX)


JPEG = "data:image/jpeg;base64," + __import__("base64").b64encode(b"\xff\xd8\xff\xe0fake").decode()


class ScreenshotTests(unittest.TestCase):
    def test_screenshot_is_committed_to_asset_branch_and_linked_in_body(self):
        import json
        calls, issue = [], []

        def handle(request):
            calls.append((request.method, request.url.path))
            if request.method == "GET" and request.url.path.endswith("/git/ref/heads/issue-assets"):
                return httpx.Response(404, json={"message": "Not Found"})
            if request.method == "GET" and request.url.path == "/repos/me/repo":
                return httpx.Response(200, json={"default_branch": "master"})
            if request.method == "GET" and request.url.path.endswith("/git/ref/heads/master"):
                return httpx.Response(200, json={"object": {"sha": "abc"}})
            if request.method == "POST" and request.url.path.endswith("/git/refs"):
                return httpx.Response(201, json={})
            if request.method == "PUT":
                body = json.loads(request.content)
                self.assertEqual(body["branch"], "issue-assets")
                return httpx.Response(201, json={})
            issue.append(json.loads(request.content))
            return httpx.Response(201, json={"number": 9, "html_url": "u", "title": "t"})

        with mock_client(handle):
            out = create_issue(CONF, "t", "正文", JPEG)
        self.assertNotIn("screenshot_error", out)
        self.assertIn("![页面截图](https://github.com/me/repo/raw/issue-assets/screenshots/", issue[0]["body"])
        self.assertIn(("PUT", [p for m, p in calls if m == "PUT"][0]), calls)

    def test_upload_failure_still_creates_issue_and_says_so(self):
        import json
        issue = []

        def handle(request):
            if request.url.path.endswith("/issues"):
                issue.append(json.loads(request.content))
                return httpx.Response(201, json={"number": 9, "html_url": "u", "title": "t"})
            return httpx.Response(403, json={"message": "Resource not accessible"})

        with mock_client(handle):
            out = create_issue(CONF, "t", "正文", JPEG)
        self.assertIn("screenshot_error", out)
        self.assertIn("截图没能上传", issue[0]["body"])

    def test_bad_screenshot_is_rejected_before_any_request(self):
        with mock_client(lambda r: self.fail("must not call GitHub")):
            for bad in ["data:text/html;base64,AAAA", "data:image/jpeg;base64,!!!", "data:image/jpeg;base64,AAAA"]:
                with self.assertRaises(IssueError) as ctx:
                    create_issue(CONF, "t", "", bad)
                self.assertEqual(ctx.exception.status, 422)


if __name__ == "__main__":
    unittest.main()


class BackgroundCreateTests(unittest.TestCase):
    """点「发布」后立刻拿到任务，建 Issue 在后台做（issue #6）。"""

    def wait(self, jid, timeout=5.0):
        import time
        end = time.time() + timeout
        while time.time() < end:
            row = github_issues.job(jid)
            if row and row["status"] != "running":
                return row
            time.sleep(0.01)
        self.fail("job did not finish")

    def test_submit_returns_before_github_answers_then_reports_the_issue(self):
        import threading
        gate = threading.Event()

        def handle(request):
            gate.wait(5)
            return httpx.Response(201, json={"number": 9, "html_url": "https://github.com/me/repo/issues/9", "title": "t"})

        with mock_client(handle):
            first = github_issues.submit(CONF, "标题", "正文")
            self.assertEqual(first["status"], "running")  # GitHub 还没回，接口已经返回了
            gate.set()
            done = self.wait(first["id"])
        self.assertEqual(done["status"], "done")
        self.assertEqual(done["result"]["number"], 9)

    def test_background_failure_is_reported_not_raised(self):
        with mock_client(lambda r: httpx.Response(404, json={"message": "Not Found"})):
            done = self.wait(github_issues.submit(CONF, "标题", "")["id"])
        self.assertEqual(done["status"], "failed")
        self.assertIn("没有权限", done["error"])

    def test_obvious_mistakes_fail_immediately(self):
        with mock_client(lambda r: self.fail("must not call GitHub")):
            with self.assertRaises(IssueError) as ctx:
                github_issues.submit({**CONF, "github_issue_token": ""}, "t", "")
            self.assertEqual(ctx.exception.status, 409)
            with self.assertRaises(IssueError) as ctx:
                github_issues.submit(CONF, "t", "", "data:image/png;base64,@@@")
            self.assertEqual(ctx.exception.status, 422)

    def test_unknown_job_is_none(self):
        self.assertIsNone(github_issues.job("nope"))
