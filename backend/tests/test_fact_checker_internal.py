import asyncio
from datetime import datetime, timezone

from app.agents.contracts import FactCheckerInput
from app.agents.fact_checker import FactCheckerAgent
from app.schemas.enums import ClaimVerificationResult
from app.tools.retrieval import InternalRetrievalTool
from tests.fakes import FakeLLM, FakeSearch, make_article, make_hit

EXTRACT = {"claims": ["某高校已开设人工智能课程"]}
VERIFY = {
    "claims": [
        {
            "claim": "某高校已开设人工智能课程",
            "result": "VERIFIED",
            "reason": "内部资料记载一致",
            "evidence_ids": ["DOC_0001"],
        }
    ],
    "issues": [],
}


class FakeKnowledge:
    def __init__(self, rows):
        self.rows = rows
        self.queries: list[str] = []

    async def search(self, query: str, top_k: int = 5):
        self.queries.append(query)
        return self.rows[:top_k]


def _row():
    return {
        "document_id": "internal-doc-1",
        "filename": "内部教学资料.txt",
        "chunk_id": "chunk-1",
        "chunk_index": 0,
        "snippet": "校内文件记载：某高校已开设人工智能课程。",
        "score": 0.8,
        "file_type": "txt",
        "created_at": datetime.now(timezone.utc),
    }


def test_fact_checker_binds_internal_evidence():
    llm = FakeLLM([EXTRACT, VERIFY])
    knowledge = FakeKnowledge([_row()])
    agent = FactCheckerAgent(
        llm=llm,
        search=FakeSearch(default=[make_hit()]),
        internal=InternalRetrievalTool(knowledge),
    )

    result = asyncio.run(
        agent.run(
            FactCheckerInput(
                task_id="TASK_0001",
                article_id="ART_0001",
                article=make_article(),
                article_version=1,
                sources=[],
            )
        )
    )

    assert result.status == "COMPLETED", result.error
    claim = result.verification_report.claims[0]
    assert claim.result == ClaimVerificationResult.VERIFIED
    assert len(claim.evidence) == 1
    assert claim.evidence[0].document_id == "internal-doc-1"
    assert claim.evidence[0].chunk_id == "chunk-1"
    assert claim.evidence[0].url is None
    # 内部资料参与核查，说明检索结果确实进了证据池
    assert knowledge.queries == ["某高校已开设人工智能课程"]
    assert "internal-doc-1" in llm.calls[-1]["user"]


def test_fact_checker_works_without_internal_tool():
    agent = FactCheckerAgent(
        llm=FakeLLM(
            [
                EXTRACT,
                {
                    "claims": [
                        {
                            "claim": "某高校已开设人工智能课程",
                            "result": "VERIFIED",
                            "reason": "网络来源一致",
                            "evidence_ids": ["EVID_0001"],
                        }
                    ],
                    "issues": [],
                },
            ]
        ),
        search=FakeSearch(default=[make_hit()]),
    )

    result = asyncio.run(
        agent.run(
            FactCheckerInput(
                task_id="TASK_0002",
                article_id="ART_0002",
                article=make_article(),
                article_version=2,
                sources=[],
            )
        )
    )

    assert result.status == "COMPLETED", result.error
    evidence = result.verification_report.claims[0].evidence
    assert evidence[0].url == "https://search.example.com/a"
    assert evidence[0].document_id is None
