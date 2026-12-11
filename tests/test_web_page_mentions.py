"""Body mentions in the console (#66 · SCR-077 · SCR-101) — the "Mentioned in" panel on a page and
a task, without mentions from a retracted page, and bare `W-<n>` · `T-<n>` linked in a rendered
body. Every name and text here is synthetic (REQ-001).
"""

import pytest
from service_samples import ADMIN, command
from test_web_pages import Client, client, service
from web_samples import DANA, SAM

from atrium.core.service import Service

pytestmark = pytest.mark.integration
__all__ = ["client", "service"]  # the fixtures, shared with test_web_pages


def page(service: Service, title: str, body: str = "") -> str:
    return service.apply(command("page.create", actor=SAM.id, title=title, body=body)).target


def panel(html: str, rel: str, direction: str) -> str:
    """The relation block `rel-<rel>-<direction>`, or "" when the detail has none."""
    marker = f'id="rel-{rel}-{direction}"'
    if marker not in html:
        return ""
    return html.split(marker, 1)[1].split('<div class="rel-block"', 1)[0]


def test_a_page_and_a_task_show_mentioned_in_without_retracted_sources(
    client: Client, service: Service
) -> None:
    guide = page(service, "안내")
    chore = service.apply(command("task.create", actor=SAM.id, title="할 일")).target
    page(service, "살아 있는 메모", f"{guide} · {chore}")
    gone = page(service, "지운 메모", f"{guide} · {chore}")
    service.apply(command("page.retract", actor=ADMIN, target=gone, reason="Old"))
    for path in (f"/pages/{guide}", f"/tasks/{chore}"):
        html = client(DANA).get(path).text
        block = panel(html, "mentions", "in")
        assert "Mentioned in" in block
        assert "살아 있는 메모" in block and "지운 메모" not in block
        assert "/links/remove" not in block  # drawn from the body, not removable here


def test_the_mentioning_page_has_no_outgoing_mentions_panel(
    client: Client, service: Service
) -> None:
    guide = page(service, "안내")
    note = page(service, "메모", f"{guide}")
    assert panel(client(DANA).get(f"/pages/{note}").text, "mentions", "out") == ""


def test_the_body_links_bare_references_but_not_code_or_links(
    client: Client, service: Service
) -> None:
    guide = page(service, "안내")
    chore = service.apply(command("task.create", actor=SAM.id, title="할 일")).target
    body = f"{guide} · {chore}\n\n`{guide}` · [안내]({guide})\n\n```\n{chore}\n```"
    note = page(service, "메모", body)
    html = client(DANA).get(f"/pages/{note}").text
    article = html.split('class="panel page-body md"', 1)[1].split("</article>", 1)[0]
    assert f'<a href="/pages/{guide}">{guide}</a>' in article
    assert f'<a href="/tasks/{chore}">{chore}</a>' in article
    assert f"<code>{guide}</code>" in article
    assert f"<pre><code>{chore}</code></pre>" in article
