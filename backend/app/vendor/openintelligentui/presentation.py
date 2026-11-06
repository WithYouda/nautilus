"""OpenIntelligentUI presentation contract, copied from commit 8391a94.
MIT, Copyright (c) Atai Barkai. See frontend/public/licenses/OpenIntelligentUI.txt.
Pure contract extracted unchanged; Nautilus owns HTTP, credentials and persistence.
"""
from pydantic import BaseModel, Field, ValidationError

JEV_URL = "https://api.typesafe.ai/v1/systemone"

VISUALIZATIONS = {
    "text": "Direct facts, prose, writing, code, conversation, or a clarification; no visual needed.",
    "table": "Basic table: exact values, records, simple side-by-side comparison; no custom interaction.",
    "bar_chart": "Compare magnitudes or rank categories with a chart.",
    "line_chart": "Show trends or change over ordered time with a chart.",
    "scatter_plot": "Show relationships between two numeric variables.",
    "distribution": "Show the spread of numerical observations with a histogram or box plot.",
    "part_to_whole": "Show proportions of one meaningful total; use few categories.",
    "flowchart": "Explain steps, branches, processes, dependencies, or decisions.",
    "static_diagram": "Explain spatial structure or relationships; interaction adds little value.",
    "interactive_diagram": "Explain a mechanism or model by changing meaningful variables or controls.",
    "animated_route": "Trip itineraries or journeys: sequentially pin numbered stops onto a real map with numbered stops and linked destination cards.",
    "map": "Explore real geographic locations with a live tiled map, selectable markers, pan and zoom.",
    "calculator": "Compute outputs from user-adjustable inputs with formulas and units.",
}

class ChoiceAnswer(BaseModel):
    type: str
    choice: str
    confidence: float = Field(ge=0, le=1)
    probabilities: dict[str, float]

def decision_from_response(raw: dict) -> dict:
    try:
        answer = ChoiceAnswer.model_validate(raw["answers"]["visualization"])
        if answer.type != "choice" or answer.choice not in VISUALIZATIONS:
            raise ValueError("unknown choice")
        if any(
            k not in VISUALIZATIONS or not 0 <= v <= 1
            for k, v in answer.probabilities.items()
        ):
            raise ValueError("invalid probabilities")
    except (KeyError, TypeError, ValueError, ValidationError) as exc:
        raise ValueError(
            "Jev returned an invalid visualization decision. Please retry."
        ) from exc
    renderer = {"text": "text", "table": "a2ui"}.get(
        answer.choice, "open_generative_ui"
    )
    return {
        "renderer": renderer,
        "visualization": answer.choice,
        "confidence": answer.confidence,
        "source": "jev",
    }
