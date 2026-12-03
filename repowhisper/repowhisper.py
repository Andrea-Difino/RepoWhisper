import functools
import os
import webbrowser
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from langchain_core.language_models.chat_models import BaseChatModel

from .agents.architect import Architect
from .agents.navigator import CodeNavigator, StructuredOutputMethod
from .agents.package_summarizer import PackageSummarizer
from .agents.reviewer import LayaReviewer
from .agents.storyteller import Storyteller
from .ingestion.source_manager import SourceManager
from .orchestration.state import ProjectState
from .orchestration.workflow import AgentsWorkflow
from .schemas.analysis_schema import AnalysisJsonValidator
from .utils.config import UserLevel
from .utils.exceptions import InterfaceError, RepoWhisperError
from .utils.token_budget import TokenUtilities


class RepoWhisper:
    """
    The main Facade for the RepoWhisper library.
    This class orchestrates the entire process from fetching the repository
    to answering complex questions using AI agents.

    It follows the Dependency Inversion Principle by accepting LangChain chat
    models that support the configured structured-output method.
    """

    def __init__(
        self,
        source_target: str,
        llm: BaseChatModel,
        user_level: UserLevel = UserLevel.JUNIOR,
        context_budget: int = TokenUtilities.DEFAULT_CONTEXT_BUDGET,
        structured_output_method: StructuredOutputMethod = "json_mode",
    ):
        """
        Initializes the RepoWhisper engine.

        Args:
            source_target (str): A public GitHub HTTP(S) repository URL.
            llm (BaseChatModel): The initialized LangChain chat model.
            user_level (UserLevel): Default JUNIOR. The user level used to tell the llm how the explanation should be\n
            \tJUNIOR: large explanation
            \tMID: mid level explanation
            \tSENIOR: very short explanation
            context_budget (int): Maximum estimated tokens of evidence (static facts, module
                notes, directory tree) handed to the Architect and the Storyteller.
                Lower it for small context windows or strict rate limits; the pipeline
                compresses the notes to fit.
            structured_output_method (StructuredOutputMethod): Provider-native
                structured output method used by the Code Navigator. Defaults
                to "json_mode".
        """
        self._print_ascii_art()

        self.source_target = source_target
        self.user_level = user_level
        self.llm = llm
        self.context_budget = context_budget
        self.structured_output_method: StructuredOutputMethod = structured_output_method

        self._source_manager = SourceManager(self.source_target)
        self._repo_path: str | None = None
        

    def _print_ascii_art(self):
        ascii_art = r"""
 ____                                         __                                          
/\  _`\                                      /\ \      __                                 
\ \ \L\ \     __   _____     ___   __  __  __\ \ \___ /\_\    ____  _____      __   _ __  
 \ \ ,  /   /'__`\/\ '__`\  / __`\/\ \/\ \/\ \\ \  _ `\/\ \  /',__\/\ '__`\  /'__`\/\`'__\
  \ \ \\ \ /\  __/\ \ \L\ \/\ \L\ \ \ \_/ \_/ \\ \ \ \ \ \ \/\__, `\ \ \L\ \/\  __/\ \ \/ 
   \ \_\ \_\ \____\\ \ ,__/\ \____/\ \___x___/' \ \_\ \_\ \_\/\____/\ \ ,__/\ \____\\ \_\ 
    \/_/\/ /\/____/ \ \ \/  \/___/  \/__//__/    \/_/\/_/\/_/\/___/  \ \ \/  \/____/ \/_/ 
                     \ \_\                                            \ \_\               
                      \/_/                                             \/_/               
        """

        print(f"\033[94m{ascii_art}\033[0m")

    def generate_documentation(self) -> str | None:
        """
        The main public method. Orchestrates source retrieval and automated
        LangGraph analysis.

        Returns:
            A formatted JSON string ready for a frontend UI if there is no error, else it returns None
        """
        try:
            navigator = CodeNavigator(
                self.llm,
                self.user_level.value,
                structured_output_method=self.structured_output_method,
            )
            navigator.validate_structured_output()

            print(f"Cloning repo from {self.source_target}")
            self._repo_path = self._source_manager.get_path()

            architect = Architect(self.llm, self.user_level.value)
            reviewer = LayaReviewer()
            storyteller = Storyteller(self.llm, self.user_level.value)
            package_summarizer = PackageSummarizer(self.llm)

            workflow = AgentsWorkflow(
                root_dir=self._repo_path,
                architect=architect,
                navigator=navigator,
                storyteller=storyteller,
                reviewer_agent=reviewer,
                package_summarizer=package_summarizer,
                context_budget=self.context_budget,
            )

            initial_state: ProjectState = {
                "architecture_summary": "",
                "tree_structure": "",
                "tree_prompt": "",
                "repo_facts": None,
                "facts_sheet": "",
                "evidence_pack": "",
                "dependency_graph": {},
                "unprocessed_files": [],
                "current_file": None,
                "current_draft": "",
                "current_one_liner": "",
                "current_line_whispers": [],
                "is_file_reading_error": False,
                "explanations": {},
                "one_liners": {},
                "line_whispers": {},
                "file_codes": {},
                "reviewer_feedback": None,
                "final_output_json": "",
            }

            final_state = workflow.graph.invoke(initial_state)

            raw_json = final_state["final_output_json"]
            
            _ = AnalysisJsonValidator.validate_string(raw_json)

            return final_state["final_output_json"]
        except KeyboardInterrupt:
            print("\nProgram interrupted by the user")
            return None
        except RepoWhisperError:
            raise
        except (TypeError, ValueError) as exc:
            raise RepoWhisperError(
                f"The repository analysis could not produce a valid result: {exc}"
            ) from exc
        finally:
            self._source_manager.cleanup()

    def analyze(
        self,
        json_path: str | Path | None = None,
        port: int = 8543,
    ) -> None:
        """
        Execute full analysis if json_path is None, save data and launch react interface locally. If json_path is passed the analysis is not executed and the interface starts immediately

        Args:
            json_path (str | Path | None): JSON file path of a previous analysis.
            port (int): port value for the web interface.
        """
        if json_path is None or str(json_path).strip() == "":
            try:
                json_content = self.generate_documentation()
            except KeyboardInterrupt:
                return

            if not json_content:
                return
        else:
            report = AnalysisJsonValidator.validate_file(json_path)
            json_content = report.model_dump_json(indent=2)

        base_dir = os.path.dirname(os.path.abspath(__file__))
        ui_dir = os.path.join(base_dir, "ui_dist")

        if not os.path.exists(ui_dir):
            raise InterfaceError(
                f"The bundled web interface was not found: {ui_dir}. "
                "Reinstall RepoWhisper or verify the package installation."
            )

        class QuietHandler(SimpleHTTPRequestHandler):
            def do_GET(self):
                if urlsplit(self.path).path == "/data.json":
                    payload = json_content.encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json; charset=utf-8")
                    self.send_header("Content-Length", str(len(payload)))
                    self.end_headers()
                    self.wfile.write(payload)
                    return

                super().do_GET()

            def log_message(self, format, *args):
                pass

        handler = functools.partial(QuietHandler, directory=ui_dir)

        try:
            httpd = ThreadingHTTPServer(("127.0.0.1", port), handler)
        except OSError as e:
            raise InterfaceError(
                f"Could not start web interface on port {port} (already in use?): {e}"
            ) from e

        with httpd:
            url = f"http://127.0.0.1:{port}"
            print(f"\nStudy interface available at: {url}")
            print("Press Ctrl+C to stop server and close the app")

            webbrowser.open(url)

            try:
                httpd.serve_forever()
            except KeyboardInterrupt:
                print("\nRepoWhisper server turned off")
