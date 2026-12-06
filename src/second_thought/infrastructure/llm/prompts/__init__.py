"""Versioned prompt definitions and their JSON contracts."""

import json
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path

from second_thought.infrastructure.llm.prompts import models


@dataclass(frozen=True)
class Prompt:
    id: str
    input_model: type[models.Input]
    output_model: type[models.Output]
    max_tokens: int

    @cached_property
    def instructions(self) -> str:
        template = Path(__file__).with_name(f"{self.id}.txt").read_text(encoding="utf-8")
        schema = json.dumps(self.output_model.model_json_schema(mode="serialization"))
        return f"{template.strip()}\nReturn only one JSON object matching this schema:\n{schema}"


PROMPTS = {
    prompt.id: prompt
    for prompt in (
        Prompt("understand_turn@v4", models.UnderstandInput, models.UnderstandOutput, 900),
        Prompt("extract_claims@v1", models.ExtractInput, models.ExtractOutput, 900),
        Prompt("judge_implicit@v3", models.JudgeInput, models.JudgeOutput, 400),
        Prompt("propose_edges@v1", models.EdgesInput, models.EdgesOutput, 400),
        Prompt("phrase_answer@v3", models.PhraseInput, models.PhraseOutput, 300),
        Prompt("leak_probes@v1", models.ProbesInput, models.ProbesOutput, 600),
        Prompt("leak_judge@v1", models.LeakJudgeInput, models.LeakJudgeOutput, 250),
    )
}
