def greet(name: str) -> str:
    """A greeting for name; the placeholder the starter's test checks."""
    name = name.strip()
    if not name:
        raise ValueError("name is empty")
    return f"Hello, {name}!"
