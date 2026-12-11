"""A synthetic Korean wiki page for Pages tests (REQ-106 · REQ-028·029 · ADR-014) — made up.

The body is long (past the MCP `get` text limit) and keeps its telling words near the end, so a hit
proves the whole latest body is indexed. Words: `회의록을` (a particle after the word), `계약서를`
(a two-letter word `계약` inside), `팀` (one letter), and `견적서` — which the second revision
replaces with `제안서`, so the earlier word must stop being found.
"""

FILLER_STEPS = 160  # paragraphs before the telling words — about 10,000 characters

WIKI_TITLE = "신규 고객 온보딩 절차"
_STEPS = "\n\n".join(
    f"### 단계 {n}\n\n담당자는 받은 자료를 확인하고 빠진 항목을 적은 뒤 다음 단계로 넘긴다."
    for n in range(1, FILLER_STEPS + 1)
)
_TAIL_V1 = (
    "## 마무리\n\n"
    "첫 미팅이 끝나면 회의록을 공유 폴더에 올린다. "
    "고객이 계약서를 돌려주면 팀 채널에 알린다. "
    "가격 문의에는 견적서 양식을 쓴다."
)
WIKI_BODY_V1 = f"# 온보딩 절차\n\n{_STEPS}\n\n{_TAIL_V1}\n"
WIKI_BODY_V2 = WIKI_BODY_V1.replace("견적서 양식", "제안서 양식")

OLD_WORD = "견적서"
NEW_WORD = "제안서"
PARTICLE_WORD = "회의록"  # the body says 회의록을
TWO_LETTER_WORD = "계약"  # inside 계약서를
ONE_LETTER_WORD = "팀"
