"""ObjectCLI - Generate a CLI interface for any object instance.

This module provides a way to expose any Python object's public methods
as CLI commands, suitable for agent interaction.
"""

from __future__ import annotations

from dataclasses import dataclass
import inspect
from io import StringIO
import shlex
from typing import Any

from cyclopts import App, CycloptsError
from rich.console import Console


@dataclass
class ExecutionResult:
    """Result of a CLI command execution."""

    success: bool
    output: str = ""
    return_value: Any = None
    error: str | None = None


class ObjectCLI:
    """Generate a CLI interface for any object instance.

    All public methods (not starting with `_`) become CLI commands.
    Supports `--help` for individual commands and global help listing all commands.
    Automatically handles both sync and async methods.

    Args:
        instance: The object to wrap with CLI interface.
        name: Optional name for the CLI. Defaults to class name.

    Example:
        ```python
        class Calculator:
            def add(self, a: int, b: int) -> int:
                '''Add two numbers.'''
                return a + b

            async def multiply_async(self, a: int, b: int) -> int:
                '''Multiply two numbers asynchronously.'''
                return a * b

        cli = ObjectCLI(Calculator())
        result = cli.execute("add 2 3")
        assert result.return_value == 5

        # Async methods work too
        result = cli.execute("multiply_async 2 3")
        assert result.return_value == 6

        # Or use execute_async if you're in an async context
        result = await cli.execute_async("multiply_async 2 3")
        assert result.return_value == 6
        ```
    """

    def __init__(self, instance: Any, *, name: str | None = None):
        self._instance = instance
        self._app = App(
            name=name or type(instance).__name__,
            exit_on_error=False,
            print_error=False,
        )
        self._register_methods()

    def _register_methods(self) -> None:
        """Register all public methods as CLI commands."""
        for attr_name in dir(self._instance):
            if attr_name.startswith("_"):
                continue
            attr = getattr(self._instance, attr_name)
            if callable(attr) and not isinstance(attr, type):
                # Skip class objects and non-callables
                if inspect.ismethod(attr) or inspect.isfunction(attr):
                    self._app.command(name=attr_name)(attr)
                elif callable(attr) and not inspect.isclass(attr):
                    # Handle other callables like functools.partial
                    self._app.command(name=attr_name)(attr)

    def _capture_output(self, tokens: list[str]) -> tuple[str, Any]:
        """Execute command and capture console output.

        Returns:
            Tuple of (captured_output, return_value).
        """
        string_io = StringIO()
        console = Console(file=string_io, force_terminal=False, width=120)

        return_value = self._app(
            tokens,
            console=console,
            error_console=console,
            result_action="return_value",
        )

        output = string_io.getvalue()
        return output, return_value

    async def _capture_output_async(self, tokens: list[str]) -> tuple[str, Any]:
        """Execute command asynchronously and capture console output.

        Returns:
            Tuple of (captured_output, return_value).
        """
        string_io = StringIO()
        console = Console(file=string_io, force_terminal=False, width=120)

        return_value = await self._app.run_async(
            tokens,
            console=console,
            error_console=console,
            result_action="return_value",
        )

        output = string_io.getvalue()
        return output, return_value

    def execute(self, command: str) -> ExecutionResult:
        """Execute a CLI command string.

        Args:
            command: The command string to execute (e.g., "add 2 3" or "--help").

        Returns:
            ExecutionResult with success status, output, return value, and any error.
        """
        tokens = shlex.split(command) if command.strip() else []

        try:
            output, return_value = self._capture_output(tokens)
            return ExecutionResult(
                success=True,
                output=output,
                return_value=return_value,
            )
        except CycloptsError as e:
            string_io = StringIO()
            console = Console(file=string_io, force_terminal=False, width=120)
            console.print(str(e))
            return ExecutionResult(
                success=False,
                output=string_io.getvalue(),
                error=str(e),
            )
        except Exception as e:  # noqa: BLE001
            return ExecutionResult(
                success=False,
                error=f"{type(e).__name__}: {e}",
            )

    async def execute_async(self, command: str) -> ExecutionResult:
        """Execute a CLI command string asynchronously.

        This method should be used when you're already in an async context
        and want to avoid potential event loop issues.

        Args:
            command: The command string to execute (e.g., "add 2 3" or "--help").

        Returns:
            ExecutionResult with success status, output, return value, and any error.
        """
        tokens = shlex.split(command) if command.strip() else []

        try:
            output, return_value = await self._capture_output_async(tokens)
            return ExecutionResult(
                success=True,
                output=output,
                return_value=return_value,
            )
        except CycloptsError as e:
            string_io = StringIO()
            console = Console(file=string_io, force_terminal=False, width=120)
            console.print(str(e))
            return ExecutionResult(
                success=False,
                output=string_io.getvalue(),
                error=str(e),
            )
        except Exception as e:  # noqa: BLE001
            return ExecutionResult(
                success=False,
                error=f"{type(e).__name__}: {e}",
            )

    def get_help(self, command: str | None = None) -> str:
        """Get help text for a command or global help.

        Args:
            command: Optional command name. If None, returns global help.

        Returns:
            Help text as string.
        """
        tokens = ["--help"] if command is None else [command, "--help"]
        output, _ = self._capture_output(tokens)
        return output

    def list_commands(self) -> list[str]:
        """List all available commands.

        Returns:
            List of command names (excluding help/version flags).
        """
        return list(self._app._registered_commands.keys())
