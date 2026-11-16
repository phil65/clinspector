"""Example demonstrating ObjectCLI usage.

This script shows how to wrap any Python object with a CLI interface
for agent interaction.
"""

import asyncio
from typing import Literal

from clinspector import ObjectCLI


class Calculator:
    """A calculator with both sync and async methods."""

    def __init__(self):
        self.memory = 0

    def add(self, a: int, b: int) -> int:
        """Add two numbers.

        Args:
            a: First number
            b: Second number

        Returns:
            Sum of a and b
        """
        result = a + b
        self.memory = result
        return result

    def subtract(self, a: int, b: int) -> int:
        """Subtract b from a."""
        result = a - b
        self.memory = result
        return result

    def multiply(self, a: int, b: int) -> int:
        """Multiply two numbers."""
        result = a * b
        self.memory = result
        return result

    def divide(self, a: float, b: float) -> float:
        """Divide a by b.

        Raises:
            ValueError: If b is zero
        """
        if b == 0:
            raise ValueError("Cannot divide by zero")
        result = a / b
        self.memory = result
        return result

    def get_memory(self) -> float:
        """Get the value stored in memory."""
        return self.memory

    def clear_memory(self) -> str:
        """Clear the memory."""
        self.memory = 0
        return "Memory cleared"

    async def async_factorial(self, n: int) -> int:
        """Calculate factorial asynchronously."""
        if n < 0:
            raise ValueError("Factorial not defined for negative numbers")
        if n <= 1:
            return 1

        # Simulate async work
        await asyncio.sleep(0.01)
        result = 1
        for i in range(2, n + 1):
            result *= i

        self.memory = result
        return result

    def power(self, base: float, exponent: float = 2.0) -> float:
        """Raise base to the power of exponent."""
        result = base**exponent
        self.memory = result
        return result

    def convert_temperature(
        self,
        value: float,
        from_unit: Literal["celsius", "fahrenheit", "kelvin"] = "celsius",
        to_unit: Literal["celsius", "fahrenheit", "kelvin"] = "fahrenheit",
    ) -> float:
        """Convert temperature between units."""
        # Convert to Celsius first
        if from_unit == "fahrenheit":
            celsius = (value - 32) * 5 / 9
        elif from_unit == "kelvin":
            celsius = value - 273.15
        else:
            celsius = value

        # Convert from Celsius to target unit
        if to_unit == "fahrenheit":
            result = celsius * 9 / 5 + 32
        elif to_unit == "kelvin":
            result = celsius + 273.15
        else:
            result = celsius

        self.memory = result
        return result


def main():
    """Demonstrate ObjectCLI usage."""
    # Create calculator instance
    calc = Calculator()

    # Wrap with CLI interface
    cli = ObjectCLI(calc, name="calculator")

    print("=== ObjectCLI Demo ===\n")

    # Example commands
    commands = [
        "add 10 5",
        "multiply 3 4",
        "get_memory",
        "power 2 8",
        "convert_temperature 100 --from-unit celsius --to-unit fahrenheit",
        "async_factorial 5",
        "divide 10 0",  # This will error
        "--help",
        "add --help",
    ]

    for command in commands:
        print(f"$ {command}")
        result = cli.execute(command)

        if result.success:
            if result.return_value is not None:
                print(f"  Result: {result.return_value}")
            if result.output.strip():
                # Print help output with indentation
                for line in result.output.strip().split("\n"):
                    print(f"  {line}")
        else:
            print(f"  Error: {result.error}")
            if result.output.strip():
                for line in result.output.strip().split("\n"):
                    print(f"  {line}")

        print()  # Empty line between commands


async def async_demo():
    """Demonstrate async ObjectCLI usage."""
    print("=== Async ObjectCLI Demo ===\n")

    calc = Calculator()
    cli = ObjectCLI(calc)

    # Use execute_async when in async context
    result = await cli.execute_async("async_factorial 6")
    print(f"async_factorial 6 = {result.return_value}")

    # Works with sync methods too
    result = await cli.execute_async("get_memory")
    print(f"Memory: {result.return_value}")


if __name__ == "__main__":
    main()

    # Run async demo
    print("\n" + "=" * 50 + "\n")
    asyncio.run(async_demo())
