from typing import Any, Literal

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.prompts import ChatPromptTemplate
from pydantic import BaseModel, Field

from ..utils.exceptions import ProviderError
from .base_agent import BaseAgent

StructuredOutputMethod = Literal["json_mode", "function_calling", "json_schema"]


class LineWhisper(BaseModel):
    line_number: int = Field(
        description="The exact 1-based line number from the numbered code snippet."
    )
    note: str = Field(
        description="A concise, high-value micro-insight (max 1-2 sentences)."
    )


class ModuleNavigationOutput(BaseModel):
    one_liner: str = Field(
        default="",
        description="One factual sentence (max 20 words) stating the module's role. Used to build the repository overview.",
    )
    explanation: str = Field(
        description="Engaging, flowing technical prose explaining the module's role and data flow, strictly respecting the target length for the user level."
    )
    line_whispers: list[LineWhisper] = Field(
        default_factory=list,
        description="Targeted line-by-line micro-notes for the most critical lines, strictly respecting the target count for the user level."
    )


class CodeNavigator(BaseAgent):
    """
    Specialized agent responsible for interpreting and explaining specific
    code fragments read from the repository.
    """

    def __init__(
        self,
        llm: BaseChatModel,
        user_level: str,
        structured_output_method: StructuredOutputMethod = "json_mode",
    ):
        """
        Initializes the CodeNavigator agent.

        Args:
            llm: The language model to be used.
            user_level: User level decided by the user ('junior', 'mid', 'senior').
            structured_output_method: Provider-native structured output method.
        """
        self.llm = llm
        self.user_level = user_level
        self.structured_output_method = structured_output_method
        self.user_level_prompt = self._get_code_navigator_prompt(user_level)
        self._prompt_template = self._get_prompt()
        if structured_output_method not in (
            "json_mode",
            "function_calling",
            "json_schema",
        ):
            raise ValueError(
                "structured_output_method must be 'json_mode', "
                "'function_calling', or 'json_schema'."
            )

        try:
            self._structured_llm = llm.with_structured_output(
                ModuleNavigationOutput,
                method=structured_output_method,
            )
        except (NotImplementedError, TypeError, ValueError) as exc:
            raise ProviderError(
                f"LangChain model {type(llm).__name__} cannot configure structured "
                f"output with method {structured_output_method!r}. Choose a method "
                "supported by this provider/model: 'json_mode', 'function_calling', "
                "or 'json_schema'."
            ) from exc

    def _get_prompt(self) -> ChatPromptTemplate:
        json_format_block = ""
        if self.structured_output_method == "json_mode":
            json_format_block = """
                REQUIRED JSON OUTPUT FORMAT:
                You must respond strictly with a valid JSON object matching this exact schema (no markdown fences, no extra keys):
                {{
                "one_liner": "One short factual sentence about the module's role",
                "explanation": "Your narrative explanation here",
                "line_whispers": [
                    {{"line_number": 12, "note": "Your concise note here"}}
                ]
                }}"""

        return ChatPromptTemplate.from_messages(
            [
                (
                    "system",
                    f"""You are the Code Navigator for RepoWhisper. Your goal is to guide a **{{user_level}}** developer through a specific code module so they understand how it works and how it fits into the system.

                GENERAL WRITING RULES:
                1. FLOWING PROSE OVER LISTS: Do NOT write a mechanical bullet-point list summarizing every function or import one by one. Write cohesive, engaging narrative technical prose.
                2. VISUAL ANCHORS: Use **bold text** strategically to highlight key classes, state transitions, and core concepts so the text is easy to scan.
                3. EXACT LINE MATCHING: In `line_whispers`, the input code is prefixed with line numbers (e.g., `12 | ...`). Always use that exact integer for `line_number`.
                4. ZERO HALLUCINATIONS: Base everything strictly on the provided code.
                5. ONE-LINER: `one_liner` is a single factual sentence (max 20 words) naming what this module is responsible for. It must not start with "This module" or "This file".

                USER LEVEL CALIBRATION & STRICT LENGTH BUDGET:
                {{user_level_prompt}}
                {json_format_block}""",
                ),
                ("user", "{query}\n\nCode:\n{context}"),
            ]
        )

    def _get_code_navigator_prompt(self, user_level: str) -> str:
        level_profiles = {
            "junior": """
            - LENGTH & STRUCTURE: Write **3 to 4 clear, well-paced paragraphs** (~220-300 words). Walk through the module's purpose, its main methods, and conclude with a short takeaway on how it protects the rest of the pipeline.
            - EXPLANATION STYLE: Use clear mental models and explain the "why" behind architectural choices without assuming prior mastery of design patterns. Keep it encouraging and crystal clear.
            - LINE WHISPERS (5 to 7 notes): Highlight key syntax mechanics, library calls, fallback behaviors, and common pitfalls on specific lines.
            """,
            "mid": """
            - LENGTH & STRUCTURE: Write **2 tight, focused paragraphs** (~130-180 words). Do NOT include an introductory filler sentence or a concluding "Overall, this module..." summary paragraph.
            - EXPLANATION STYLE: Focus directly on component integration, input/output contracts, state transitions, and error-handling boundaries.
            - LINE WHISPERS (3 to 5 notes): Point out side effects, data transformations, implicit assumptions, and fallback edge cases tied to specific lines.
            """,
            "senior": """
            - LENGTH & STRUCTURE: Be **ultra-concise**. Write **1 single, high-density paragraph** (max 90-120 words). Skip obvious method-by-method walkthroughs and NEVER write a summary/wrap-up sentence.
            - EXPLANATION STYLE: Cut straight to architectural trade-offs, I/O or memory implications, coupling, fallback semantics, and extension points.
            - LINE WHISPERS (2 to 3 notes ONLY): Annotate ONLY non-obvious lines involving runtime edge cases, OS/codec quirks, concurrency, or subtle abstraction leaks. Skip routine logic.
            """,
        }
        return level_profiles.get(user_level.lower(), level_profiles["mid"])

    def _format_code_with_line_numbers(self, code: str) -> str:
        lines = code.splitlines()
        return "\n".join(f"{idx + 1} | {line}" for idx, line in enumerate(lines))

    def validate_structured_output(self) -> None:
        """Checks the configured provider/model/method with one minimal live request."""
        if self.structured_output_method == "json_mode":
            probe_text = (
                "Return ONLY a valid JSON object with these exact keys and dummy values "
                "(no markdown, no extra text):\n"
                '{{"one_liner": "ok", "explanation": "ok", '
                '"line_whispers": [{{"line_number": 1, "note": "ok"}}]}}'
            )
        else:
            probe_text = (
                "Populate all required fields of the schema with minimal dummy values."
            )

        probe = ChatPromptTemplate.from_messages([("user", probe_text)])
        response = self._run_chain(
            probe | self._structured_llm,
            {},
            max_retries=1,
        )
        if not isinstance(response, ModuleNavigationOutput):
            raise ProviderError(
                "The configured LangChain model did not return a validated "
                "ModuleNavigationOutput during the structured-output check."
            )

    def analyze(self, query: str, context: Any) -> Any:
        """
        Processes the query against the code context using the injected LLM.
        """

        chain = self._prompt_template | self._structured_llm

        numbered_code = self._format_code_with_line_numbers(context)
        response: ModuleNavigationOutput = self._run_chain(
            chain,
            {
                "context": numbered_code,
                "query": query,
                "user_level": self.user_level.upper(),
                "user_level_prompt": self.user_level_prompt,
            },
        )

        if not isinstance(response, ModuleNavigationOutput):
            raise ProviderError(
                "The configured LangChain model did not return a validated "
                "ModuleNavigationOutput instance."
            )

        return response.model_dump()
