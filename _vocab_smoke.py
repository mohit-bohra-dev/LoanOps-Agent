import sys; sys.path.insert(0, r"D:/Programming-Projects/LoanOps-Agent")
import asyncio, json, sys
from packages.eakg.artifact_store import get_eakg_artifact_store
from packages.eakg.semantic.vocabulary import run_vocabulary_discovery

async def main():
    arts = get_eakg_artifact_store(); arts.ensure_schema()
    r = await run_vocabulary_discovery({
        "domain": "escrow",
        "space_keys": ["SC"],
        "max_sections": 2,
        "force": True,
        "few_shot_k": 0,
        "self_verify": False,
        "prompt_version": "candidate-term-extraction-v3",
        "_arts": arts,
    })
    keys = ["status","section_count","candidates_written","llm_attempted","llm_failed","llm_cache_hit","llm_raw_items","llm_kept","llm_dropped_ungrounded","llm_verify_rejected","extraction_run_id"]
    print(json.dumps({k: r.get(k) for k in keys}, indent=2))
    print("ERROR:", r.get("error"))

asyncio.run(main())
