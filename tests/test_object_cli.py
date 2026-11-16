"""Tests for ObjectCLI."""

import asyncio
from typing import Literal

from clinspector.object_cli import ExecutionResult, ObjectCLI


class Calculator:
    """A simple calculator for testing."""

    def add(self, a: int, b: int) -> int:
        """Add two numbers.

        Args:
            a: First number.
            b: Second number.

        Returns:
            Sum of a and b.
        """
        return a + b

    def multiply(self, a: int, b: int) -> int:
        """Multiply two numbers."""
        return a * b

    def greet(self, name: str = "World") -> str:
        """Greet someone."""
        return f"Hello, {name}!"

    def divide(self, a: float, b: float) -> float:
        """Divide a by b."""
        if b == 0:
            raise ValueError("Cannot divide by zero")
        return a / b

    def _private_method(self) -> str:
        """This should not be exposed."""
        return "secret"


def test_basic_execution():
    cli = ObjectCLI(Calculator())
    result = cli.execute("add 2 3")
    assert result.success
    assert result.return_value == 5  # noqa: PLR2004
    assert result.error is None


def test_multiply():
    cli = ObjectCLI(Calculator())
    result = cli.execute("multiply 4 5")
    assert result.success
    assert result.return_value == 20  # noqa: PLR2004


def test_default_argument():
    cli = ObjectCLI(Calculator())
    result = cli.execute("greet")
    assert result.success
    assert result.return_value == "Hello, World!"


def test_named_argument():
    cli = ObjectCLI(Calculator())
    result = cli.execute("greet --name Alice")
    assert result.success
    assert result.return_value == "Hello, Alice!"


def test_positional_argument():
    cli = ObjectCLI(Calculator())
    result = cli.execute("greet Bob")
    assert result.success
    assert result.return_value == "Hello, Bob!"


def test_global_help():
    cli = ObjectCLI(Calculator())
    result = cli.execute("--help")
    assert result.success
    assert "add" in result.output
    assert "multiply" in result.output
    assert "greet" in result.output
    assert "divide" in result.output


def test_command_help():
    cli = ObjectCLI(Calculator())
    result = cli.execute("add --help")
    assert result.success
    assert "Add two numbers" in result.output


def test_get_help_method():
    cli = ObjectCLI(Calculator())
    help_text = cli.get_help()
    assert "add" in help_text
    assert "multiply" in help_text


def test_get_command_help():
    cli = ObjectCLI(Calculator())
    help_text = cli.get_help("add")
    assert "Add two numbers" in help_text


def test_list_commands():
    cli = ObjectCLI(Calculator())
    commands = cli.list_commands()
    assert "add" in commands
    assert "multiply" in commands
    assert "greet" in commands
    assert "divide" in commands
    assert "_private_method" not in commands


def test_private_methods_not_exposed():
    cli = ObjectCLI(Calculator())
    result = cli.execute("_private_method")
    # Should fail because private methods aren't registered
    assert not result.success or "unknown" in result.output.lower() or result.error


def test_invalid_command():
    cli = ObjectCLI(Calculator())
    result = cli.execute("nonexistent")
    assert not result.success or "unknown" in (result.error or result.output).lower()


def test_missing_required_argument():
    cli = ObjectCLI(Calculator())
    result = cli.execute("add 5")
    assert not result.success


def test_exception_in_method():
    cli = ObjectCLI(Calculator())
    result = cli.execute("divide 10 0")
    assert not result.success
    assert result.error is not None
    assert "zero" in result.error.lower()


def test_custom_name():
    cli = ObjectCLI(Calculator(), name="calc")
    help_text = cli.get_help()
    assert "calc" in help_text.lower() or "Calculator" not in help_text


def test_empty_command():
    cli = ObjectCLI(Calculator())
    result = cli.execute("")
    # Should show help or return gracefully
    assert result.success
    assert result.output  # Should have some output (help)


def test_execution_result_dataclass():
    result = ExecutionResult(success=True, output="test", return_value=42)
    assert result.success is True
    assert result.output == "test"
    assert result.return_value == 42  # noqa: PLR2004
    assert result.error is None


def test_float_arguments():
    cli = ObjectCLI(Calculator())
    result = cli.execute("divide 10.5 2.5")
    assert result.success
    assert result.return_value == 4.2  # noqa: PLR2004


class AsyncMethods:
    """Test class with async methods."""

    async def async_add(self, a: int, b: int) -> int:
        """Add two numbers asynchronously."""
        await asyncio.sleep(0.01)  # Simulate async work
        return a + b

    async def async_greet(self, name: str = "World") -> str:
        """Greet someone asynchronously."""
        await asyncio.sleep(0.01)
        return f"Hello, {name}!"

    def sync_method(self) -> str:
        """A sync method in the same class."""
        return "sync result"


class AdvancedTypes:
    """Test class with advanced type hints."""

    def with_literal(self, mode: Literal["fast", "slow", "normal"] = "normal") -> str:
        """Select a mode."""
        return f"Mode: {mode}"

    def with_union(self, value: int | str) -> str:
        """Accept int or string."""
        return f"Value: {value} (type: {type(value).__name__})"

    def with_bool(self, flag: bool = False) -> str:
        """Boolean flag."""
        return f"Flag is {flag}"

    def with_list(self, items: list[str] | None = None) -> str:
        """Accept a list."""
        return f"Items: {items}"


def test_literal_type():
    cli = ObjectCLI(AdvancedTypes())
    result = cli.execute("with-literal --mode fast")
    assert result.success
    assert result.return_value == "Mode: fast"


def test_literal_type_invalid():
    cli = ObjectCLI(AdvancedTypes())
    result = cli.execute("with-literal --mode invalid")
    assert not result.success


def test_literal_type_default():
    cli = ObjectCLI(AdvancedTypes())
    result = cli.execute("with-literal")
    assert result.success
    assert result.return_value == "Mode: normal"


def test_union_type_int():
    cli = ObjectCLI(AdvancedTypes())
    result = cli.execute("with-union 42")
    assert result.success
    assert "42" in result.return_value


def test_union_type_str():
    cli = ObjectCLI(AdvancedTypes())
    result = cli.execute("with-union hello")
    assert result.success
    assert "hello" in result.return_value


def test_bool_flag_default():
    cli = ObjectCLI(AdvancedTypes())
    result = cli.execute("with-bool")
    assert result.success
    assert result.return_value == "Flag is False"


def test_bool_flag_set():
    cli = ObjectCLI(AdvancedTypes())
    result = cli.execute("with-bool --flag")
    assert result.success
    assert result.return_value == "Flag is True"


def test_async_method():
    cli = ObjectCLI(AsyncMethods())
    result = cli.execute("async_add 3 4")
    assert result.success
    assert result.return_value == 7  # noqa: PLR2004


def test_async_method_with_default():
    cli = ObjectCLI(AsyncMethods())
    result = cli.execute("async_greet")
    assert result.success
    assert result.return_value == "Hello, World!"


def test_async_method_with_arg():
    cli = ObjectCLI(AsyncMethods())
    result = cli.execute("async_greet --name Alice")
    assert result.success
    assert result.return_value == "Hello, Alice!"


def test_mixed_sync_async_methods():
    cli = ObjectCLI(AsyncMethods())

    # Test sync method works
    result = cli.execute("sync_method")
    assert result.success
    assert result.return_value == "sync result"

    # Test async method works
    result = cli.execute("async_add 5 6")
    assert result.success
    assert result.return_value == 11  # noqa: PLR2004


def test_async_help():
    cli = ObjectCLI(AsyncMethods())
    result = cli.execute("async_add --help")
    assert result.success
    assert "Add two numbers asynchronously" in result.output


async def test_async_execute_method():
    cli = ObjectCLI(AsyncMethods())
    result = await cli.execute_async("async_add 7 8")
    assert result.success
    assert result.return_value == 15  # noqa: PLR2004


async def test_async_execute_with_sync_method():
    cli = ObjectCLI(AsyncMethods())
    result = await cli.execute_async("sync_method")
    assert result.success
    assert result.return_value == "sync result"


async def test_async_execute_help():
    cli = ObjectCLI(AsyncMethods())
    result = await cli.execute_async("--help")
    assert result.success
    assert "async_add" in result.output
    assert "sync_method" in result.output


async def test_async_execute_error():
    cli = ObjectCLI(Calculator())
    result = await cli.execute_async("divide 10 0")
    assert not result.success
    assert result.error is not None
    assert "zero" in result.error.lower()
