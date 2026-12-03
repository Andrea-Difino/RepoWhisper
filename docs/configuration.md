# Configuration

## LLM configuration

The facade accepts a LangChain `BaseChatModel` that supports the configured
structured-output method, so provider configuration is kept outside RepoWhisper:

```python
import os

from dotenv import load_dotenv
from langchain_groq import ChatGroq

load_dotenv()

llm = ChatGroq(
    api_key=os.environ["GROQ_API_KEY"],
    model="openai/gpt-oss-120b",
    max_tokens=6000,
)
```

The example application loads environment variables with `python-dotenv`.
Use the provider's LangChain integration and pass the resulting model to
`RepoWhisper`.

The Code Navigator requests a Pydantic-validated `ModuleNavigationOutput`.
By default it uses the provider's `json_mode`. If the selected model does not
support that method, choose a structured-output method supported by that
provider/model:

```python
engine = RepoWhisper(
    source_target="https://github.com/owner/repository",
    llm=llm,
    structured_output_method="function_calling",  # or "json_schema"
)
```

Supported method names and behavior vary between LangChain integrations and
model versions. Before cloning the repository, RepoWhisper makes one small live
structured-output request with the configured provider, model, and method. This
adds one short model call to each analysis and fails early if the provider
rejects the method or does not return the validated schema. RepoWhisper does
not fall back to free-form text or permissive JSON parsing.

### Compatibility matrix

The table summarizes indicative support across LangChain integrations and the
recommended method. Availability may vary by integration version and model.

| LangChain provider | `json_mode` (default) | `function_calling` | `json_schema` | Recommended method |
|---|---|---|---|---|
| `ChatOpenAI` | Yes | Yes | Yes (GPT-4o/o-series) | `json_schema` or `json_mode` |
| `ChatGroq` | Yes | Yes | Depends on model | `json_mode` |
| `ChatOllama` | Yes | Only models supporting tools | Yes (recent Ollama versions) | `json_mode` |
| `ChatAnthropic` | No | Yes | Yes (Claude 3.5+/4) | `function_calling` |

Set the method with `structured_output_method` in the `RepoWhisper` constructor.
The preflight checks the selected method against the configured live provider
and model; this table does not replace that check.

## Optional integrations

Provider integrations are optional dependencies. Install only the one needed
by the application:

- `RepoWhisper[groq]`
- `RepoWhisper[ollama]`
- `RepoWhisper[openai]`
- `RepoWhisper[anthropic]`

The `ChatGoogleGenerativeAI` integration shown above is not bundled as a
RepoWhisper extra and must be installed separately.

The generated frontend data is written to
`repowhisper/ui_dist/data.json` when `analyze()` is used.

## Context budget

```python
engine = RepoWhisper(source_target, llm, UserLevel.MID, context_budget=4000)
```

`context_budget` (default `6000`) is the maximum estimated number of tokens of
evidence given to the Architect and the Storyteller. Lower it for models with a
small context window or strict per-minute token limits: the per-file notes are
compressed to fit. The model still needs room for its own instructions and output on
top of the budget. Token counts are estimated (about 3.5 characters per token), so
they are intentionally conservative rather than tokenizer-exact.

## Laya Reviewer

The Reviewer is local and is not configured through LangChain. On first use,
RepoWhisper downloads and caches the Vega reader, its backbone model, and the
RepoWhisper calibration files. The review step requires no provider API key and
does not consume tokens.

## Source paths


```python
engine = RepoWhisper(
    source_target="https://github.com/...",
    llm=llm,
    user_level=UserLevel.JUNIOR,
)
```

`source_target` is an `http://github.com/` or `https://github.com/` repository
URL. The source manager does not accept local filesystem paths.

Repositories are cloned into a temporary directory and removed during
cleanup after analysis.
