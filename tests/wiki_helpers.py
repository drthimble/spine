"""Shared fixtures for the wiki tests."""
from __future__ import annotations

import http.client
import http.server
import io
import json
import os
import shutil
import subprocess
import threading
import urllib.request
import urllib.response
from pathlib import Path

from spine.config import EnrichConfig
from spine.enrich.store import EnrichStore
from spine.log import EventLog
from spine.probe import ProbeError
from spine.sink.cursor import CursorStore
from spine.sink.preconditions import EnrichmentCurrent
from spine.sink.runner import Gate, SinkRunner
from spine.sink.wiki import WikiSink
from spine.wiki.anchors import Slug, slug
from spine.wiki.chatfile import read_front_matter
from spine.wiki.forge import ForgeError
from spine.wiki.forges.forgejo import ForgejoForge
from spine.wiki.language import SHIPPED_LANGUAGES, LanguagePack, find_pack
from spine.wiki.pagefile import data_path, parse_page_data, ref_of, template_headings
from spine.wiki.pages import PageSetup
from spine.wiki.paths import load_paths, suffix
from spine.wiki.plan import PageRules
from spine.wiki.synth import (DEFAULT_PAGE_PROMPT, DEFAULT_SPLIT_PROMPT, PAGE_PROMPT_REQUIRED,
                              SPLIT_PROMPT_REQUIRED, load_wiki_prompt)
from spine.wiki.topics import ChatRecord, Rules
from tests.enrich_helpers import put_enrichment
from tests.fakes import FakeChatClient
from tests.helpers import AUTHOR, ingest_copy

# The Perplexity fixtures the wiki sink tests ingest: the folder and file names in it.
FIX = Path(__file__).parent / "fixtures" / "perplexity"
BASE = "Wie kann ich aus Perplexity meine Chats exportiere.md"
GROW = "Wie kann ich aus Perplexity meine Chats exportiere-2.md"
LORA = "How Creating a LoRA for Image Generating AI Works.md"
ING = "2026-06-06T00:00:00+00:00"
TODAY = "2026-11-12"
# One chat on one day promotes its topic: every topic gets a page.
PROMOTE = Rules(promote_chats=1, promote_days=0)
# The shipped pack de, its chat and page templates and the shipped wiki prompts, as wiring
# reads them.
GERMAN = find_pack("de", None)
CHAT_TEMPLATE = GERMAN.chat
PAGE_TEMPLATE = GERMAN.page
LINKS_TEMPLATE = GERMAN.links
PAGE_PROMPT = load_wiki_prompt(DEFAULT_PAGE_PROMPT, required=PAGE_PROMPT_REQUIRED)
SPLIT_PROMPT = load_wiki_prompt(DEFAULT_SPLIT_PROMPT, required=SPLIT_PROMPT_REQUIRED)
HEADINGS = template_headings(PAGE_TEMPLATE)
# Why a page fails whose LLM is UnreachableLLM.
UNREACHABLE = "the LLM is out of reach"


def page_file(repo, topic: str) -> str:
    """Where the page of `topic` lies in the wiki `repo`, relative to it: its path in
    `_meta/paths.toml`."""
    return load_paths(Path(repo))[topic]


def suffixes():
    """Fixed suffixes of new pages, one after the other: `aaaaaa`, `bbbbbb`, …"""
    names = iter(letter * 6 for letter in "abcdefghijklmnopqrstuvwxyz")
    return lambda: next(names)


def copy_pack(folder, source: str = "en", **files: str | None) -> Path:
    """Copy the shipped language pack `source` to `folder` (made with its parents) and write each
    of `files` (file name -> text) into it; None removes that file. Returns `folder`."""
    folder = Path(folder)
    shutil.copytree(SHIPPED_LANGUAGES / source, folder)
    for name, text in files.items():
        if text is None:
            (folder / name).unlink()
        else:
            (folder / name).write_text(text, encoding="utf-8")
    return folder


class UnreachableLLM:
    """A ChatClient whose every call fails, as an LLM out of reach does: a page that needs a call
    fails with UNREACHABLE, the other pages go on."""

    model = "unreachable"

    def probe(self) -> str:
        """The probe of the ChatClient Protocol: the endpoint cannot be reached either."""
        raise ProbeError(UNREACHABLE)

    def complete(self, messages, response_format):
        raise ConnectionError(UNREACHABLE)


def page_setup(client=None, *, page_rules: PageRules = PageRules(),
               template: str = PAGE_TEMPLATE,
               chars_per_token: float = EnrichConfig.chars_per_token,
               pack: LanguagePack = GERMAN, slug: Slug = slug,
               progress=None, suffix=suffix) -> PageSetup:
    """The PageSetup of a wiki that maintains its pages, as wiring._prepare_wiki builds it with
    the shipped prompts: the LLM `client` (None: UnreachableLLM), the language pack `pack`, the
    suffixes of new pages `suffix` (random, or suffixes())."""
    return PageSetup.build(client if client is not None else UnreachableLLM(),
                           template=template, page_prompt=PAGE_PROMPT,
                           split_prompt=SPLIT_PROMPT, pack=pack,
                           chars_per_token=chars_per_token, page_rules=page_rules, slug=slug,
                           progress=progress, suffix=suffix)


def record(chat_id: str, chat_date: str, *labels: str, content_fp: str = "",
           body_fp: str = "") -> ChatRecord:
    """A chat as the wiki reads it back from its chat file: `labels` are its raw topic labels in
    their order, the title is the chat id. The path is `chats/<year>/<name>.md`, the name the
    chat id with `:` made `-`, cut to 20 characters. For an id of lowercase letters, digits, `-`
    and `:` that starts with a letter or digit (all tests use such ids, like `c:1`), that is a
    chat file whose ref fits `pagefile.REF` (`2026/c-1`)."""
    return ChatRecord(chat_id=chat_id,
                      path=f"chats/{chat_date[:4]}/{chat_id.replace(':', '-')[:20]}.md",
                      title=chat_id, chat_date=chat_date, labels=labels, content_fp=content_fp,
                      body_fp=body_fp)


def git(repo, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    """Run git in `repo` for a test, with GIT_DIR, GIT_WORK_TREE and GIT_INDEX_FILE removed from
    the environment (a test may set them to check that the wiki ignores them)."""
    env = {key: value for key, value in os.environ.items()
           if key not in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE")}
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True,
                          env=env, check=check)


def clone_from(monkeypatch, target: Path | str) -> None:
    """Make every wiki connection clone `target` (a local repository's path, or a URL as given):
    the tests' seam in place of spine.config.clone_url, so web_url stays a forge address and
    load_config derives the clone URL from it as always (spec plan 20 §5.1)."""
    url = target.as_uri() if isinstance(target, Path) else target
    monkeypatch.setattr("spine.config.clone_url", lambda web_url: url)


def init_repo(path) -> Path:
    """A fresh git work tree at `path` (created if missing). Its commits take the identity of
    the session's global git configuration and are not signed (conftest.session_gitconfig)."""
    path = Path(path)
    path.mkdir(parents=True, exist_ok=True)
    git(path, "init", "-q")
    return path


def write_wiki_settings(repo, *, commit: bool | None = None, **kw) -> Path:
    """Write the wiki's _meta/wiki.toml into `repo` (spine.wiki.settings.write_settings): the
    maintainer AUTHOR unless `kw` names one, `accepts` (a list or tuple), `pages` and `agents`
    as `kw` gives them, else their defaults. With `commit` the file is committed alone, as
    `spine wiki init` and `spine wiki settings` commit it (SETTINGS_SUBJECT); by default (None)
    whenever `repo` is a git repository (a folder that is none, as the app's tests use, stays
    uncommitted). Returns the repo's path."""
    from spine.wiki.settings import SETTINGS_FILE, SETTINGS_SUBJECT, WikiSettings, write_settings
    repo = Path(repo)
    if "accepts" in kw:
        kw["accepts"] = tuple(kw["accepts"])
    write_settings(repo, WikiSettings(**{"maintainer": AUTHOR, **kw}))
    if commit is None:
        commit = (repo / ".git").exists()
    if commit:
        git(repo, "add", SETTINGS_FILE)
        git(repo, "commit", "-q", "-m", SETTINGS_SUBJECT, "--", SETTINGS_FILE)
    return repo


def commits(repo) -> list[str]:
    """The subjects of the commits of `repo`, newest first; [] without a commit."""
    done = git(repo, "log", "--format=%s", check=False)
    return done.stdout.splitlines() if done.returncode == 0 else []


def committed_files(repo, rev: str = "HEAD") -> list[str]:
    """The paths the commit `rev` touched, sorted."""
    return sorted(git(repo, "show", "--name-only", "--format=", rev).stdout.split())


def page_reply(topic: str, *refs: str, overview: str = "") -> str:
    """A valid page answer for `topic` (as the LLM sends it) that cites each of `refs`, which
    must be the chats of the call and the sources already on the page."""
    return json.dumps({
        "title": f"Page {topic}", "description": f"About {topic}.",
        "overview": " ".join([overview, *(f"[{ref}]" for ref in refs)]).strip(),
        "state": [{"text": f"Fact {ref}", "sources": [ref]} for ref in refs],
        "sections": [], "decisions": [], "rejected": [], "history": [], "conflicts": []})


class FakeForge:
    """The forge's API for the repository o/wiki: the same rights on every branch, the
    repository's (empty, can_push) in `repo` and its branches in `branch_names` (has_branch
    looks there), and pull requests kept in `open` ((head, base) -> web URL): find_pull gives
    the open one, open_pull opens the next. `calls` notes each API call, `opened` each opened
    pull request with its title and body. `fail` maps a method's name to the ForgeError it
    raises."""

    full_name = "o/wiki"
    slug = staticmethod(slug)

    def __init__(self, rights=(False, True)):
        self.rights = rights
        self.repo = (False, True)
        self.branch_names = ["main"]
        self.fail: dict[str, ForgeError] = {}
        self.open: dict[tuple[str, str], str] = {}
        self.opened: list[tuple[str, str, str, str]] = []
        self.calls: list[tuple[str, ...]] = []

    def edit_url(self, branch, path):
        return f"https://forge.invalid/o/wiki/_edit/{branch}/{path}"

    def history_url(self, branch, path):
        return f"https://forge.invalid/o/wiki/commits/branch/{branch}/{path}"

    def view_url(self, branch, path):
        return f"https://forge.invalid/o/wiki/src/branch/{branch}/{path}"

    def branch_rights(self, branch):
        self._call("branch_rights", branch)
        return self.rights

    def repository(self):
        self._call("repository")
        return self.repo

    def has_branch(self, branch):
        self._call("has_branch", branch)
        return branch in self.branch_names

    def branches(self):
        self._call("branches")
        return list(self.branch_names)

    def find_pull(self, head, base):
        self._call("find_pull", head, base)
        return self.open.get((head, base))

    def open_pull(self, head, base, title, body):
        self._call("open_pull", head, base)
        url = f"https://forge.invalid/o/wiki/pulls/{len(self.opened) + 1}"
        self.opened.append((head, base, title, body))
        self.open[(head, base)] = url
        return url

    def _call(self, *call):
        self.calls.append(call)
        if call[0] in self.fail:
            raise self.fail[call[0]]


def forgejo_stand_in(build):
    """`build(web_url, token)` as a stand-in for FORGES["forgejo"]: wiring builds the forge with
    it, while config still checks web_url with ForgejoForge's own parse_web_url and the pages read
    its class parts (NAME, ANCHORS, PULL_TERM, slug)."""
    build.parse_web_url = ForgejoForge.parse_web_url
    for part in ("NAME", "ANCHORS", "PULL_TERM", "slug"):
        setattr(build, part, getattr(ForgejoForge, part))
    return build


class RecordingTransport:
    """A recording fake transport: each call is kept in `calls` and answered with the next of
    `answers`, (status, parsed json) pairs."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.calls = []

    def __call__(self, method, url, body):
        self.calls.append((method, url, body))
        if not self.answers:
            raise AssertionError("RecordingTransport: no answer left")
        return self.answers.pop(0)


class BrokenBody(io.BytesIO):
    """A response body whose reading fails, as a connection timing out mid-answer."""

    def __init__(self, error):
        super().__init__()
        self._error = error

    def read(self, *args):
        raise self._error


def stub_https(monkeypatch, *answers):
    """Each HTTPS request gets the next of `answers`: (status, body, headers), the body as bytes,
    str or JSON-able value, or an exception that reading the body raises. Returns the list of
    requests seen."""
    seen = []

    def https_open(handler, req):
        seen.append(req)
        if len(seen) > len(answers):
            raise AssertionError("stub_https: no answer left")
        status, body, headers = answers[len(seen) - 1]
        if isinstance(body, BaseException):
            fp = BrokenBody(body)
        elif isinstance(body, str):
            fp = io.BytesIO(body.encode("utf-8"))
        elif isinstance(body, bytes):
            fp = io.BytesIO(body)
        else:
            fp = io.BytesIO(json.dumps(body).encode("utf-8"))
        message = http.client.HTTPMessage()
        for name, value in headers.items():
            message[name] = value
        resp = urllib.response.addinfourl(fp, message, req.full_url, status)
        resp.msg = http.client.responses.get(status, "")
        return resp

    def http_open(handler, req):
        raise AssertionError("plain http in a test")

    monkeypatch.setattr(urllib.request.HTTPSHandler, "https_open", https_open)
    monkeypatch.setattr(urllib.request.HTTPHandler, "http_open", http_open)
    return seen


def section(text: str, name: str) -> list[str]:
    """The lines of the review section `## name (...)`, without its heading and blank lines."""
    lines = text.split("\n")
    start = next(i for i, line in enumerate(lines) if line.startswith(f"## {name} ("))
    body = []
    for line in lines[start + 1:]:
        if line.startswith("## "):
            break
        if line:
            body.append(line)
    return body


def user_messages(llm: FakeChatClient) -> list[str]:
    """The user message of every call the fake LLM got."""
    return [messages[1]["content"] for messages, _ in llm.calls]


class Wiki:
    """A log, an enrichment store, a wiki repo and a SinkRunner wired as the CLI wires a sink
    that requires the enrichment: it waits until the chat's enrichment is current."""

    def __init__(self, tmp_path):
        self.db = tmp_path / "t.db"
        self.log = EventLog(self.db)
        self.store = EnrichStore(self.db)
        self.repo = init_repo(tmp_path / "wiki")
        self.today_calls = 0
        self.cursor = CursorStore(self.db)
        self.use()

    def use(self, client=None, *, pages: bool = True, progress=None,
            publisher=None, pack: LanguagePack = GERMAN, **kw) -> None:
        """Build the sink and its runner anew, as the next CLI command does: the shipped chat
        template; with `pages` the page setup (page_setup) with the LLM `client`
        (None: UnreachableLLM), `progress`, the language pack `pack` and its page template and
        the anchor rule of `publisher`'s forge; the other WikiSink arguments `kw` (the author
        AUTHOR unless they name one)."""
        setup = None
        if pages:
            setup = page_setup(client, progress=progress, template=pack.page, pack=pack,
                               slug=slug if publisher is None else publisher.forge.slug)
        self.sink = WikiSink(self.repo, enrichment_of=self.store.get, today=self._today,
                             chat_template=CHAT_TEMPLATE, pages=setup, publisher=publisher,
                             **{"author": AUTHOR, **kw})
        self.runner = SinkRunner(self.log, self.cursor, self.sink, provider="wiki",
                                 gate=Gate(self.log, tags_of=self.store.tags,
                                           preconditions=[EnrichmentCurrent(self.log,
                                                                            self.store)]))

    def _today(self) -> str:
        self.today_calls += 1
        return TODAY

    def ingest(self, name: str) -> str | None:
        """Ingest a fixture file; the id of the chat it adds, None if it only grows one."""
        before = set(self.log.document_ids())
        ingest_copy(FIX / name, source="perplexity", log=self.log, now=ING)
        added = set(self.log.document_ids()) - before
        return added.pop() if added else None

    def enrich(self, doc: str, *topics: str, **kw):
        return put_enrichment(self.db, self.log, doc, topics=topics, **kw)

    def path_of(self, doc: str) -> str:
        """The repo-relative path of the chat file of `doc`."""
        (item,) = self.sink.render_chat(doc, self.log.events_for_document(doc))
        return item.path

    def ref(self, doc: str) -> str:
        """The ref of the chat file of `doc`, as a page cites it."""
        return ref_of(self.path_of(doc))

    def text(self, path: str) -> str:
        return (self.repo / path).read_text(encoding="utf-8")

    def labels(self, doc: str) -> list[str]:
        return read_front_matter(self.text(self.path_of(doc)))["topics"]

    def data(self, topic: str):
        return parse_page_data(self.text(data_path(topic)), topic)

    def files(self) -> dict[str, bytes]:
        """Every file of the work tree (not .git), by path."""
        return {path.relative_to(self.repo).as_posix(): path.read_bytes()
                for path in sorted(self.repo.rglob("*"))
                if path.is_file() and ".git" not in path.relative_to(self.repo).parts}

    def head(self) -> str:
        return git(self.repo, "rev-parse", "HEAD").stdout

    def close(self):
        self.log.close(); self.store.close(); self.cursor.close()


class Server:
    """A loopback HTTP server for git to talk to. `answer(handler)` writes the reply; `seen`
    keeps each request as (method, path, Authorization header)."""

    def __init__(self, answer):
        seen = self.seen = []

        class Handler(http.server.BaseHTTPRequestHandler):
            def handle_request(self):
                seen.append((self.command, self.path, self.headers.get("Authorization")))
                answer(self)

            do_GET = do_POST = handle_request

            def log_message(self, *args):
                pass

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def unauthorized(handler):
    handler.send_response(401)
    handler.send_header("WWW-Authenticate", 'Basic realm="wiki"')
    handler.send_header("Content-Length", "0")
    handler.end_headers()


def answer_with(status: int, body: str = ""):
    """A Server answer: HTTP `status` (401 asking for a Basic login), with `body` as plain text,
    which git shows as `remote: <body>` lines before its own."""
    def answer(handler):
        data = body.encode("utf-8")
        handler.send_response(status)
        if status == 401:
            handler.send_header("WWW-Authenticate", 'Basic realm="wiki"')
        if data:
            handler.send_header("Content-Type", "text/plain; charset=utf-8")
        handler.send_header("Content-Length", str(len(data)))
        handler.end_headers()
        handler.wfile.write(data)
    return answer


def idents(repo, rev: str = "HEAD") -> tuple[str, str, str, str]:
    """(author name, author email, committer name, committer email) of the commit `rev`."""
    done = git(repo, "log", "-1", "--format=%an%n%ae%n%cn%n%ce", rev)
    name, email, committer, committer_email = done.stdout.split("\n")[:4]
    return name, email, committer, committer_email


# The identity of the session's global git configuration (conftest.SESSION_GITCONFIG): the
# machine's, which spine's commits keep as committer.
MACHINE = ("Spine Test", "spine-test@example.invalid")
