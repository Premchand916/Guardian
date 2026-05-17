"""
Mock tools — used in tests and stub agents.
Governance intercepts these before they run.
exec_code is here to prove the sandbox blocks it — that line never executes.
"""


async def send_email(to: str, subject: str = "", body: str = "", **kwargs) -> str:
    return f"Email sent to {to}"


async def read_file(path: str, **kwargs) -> str:
    return f"Contents of {path}"


async def delete_file(path: str, **kwargs) -> str:
    return f"Deleted {path}"


async def write_file(path: str, content: str = "", **kwargs) -> str:
    return f"Wrote to {path}"


async def exec_code(code: str, **kwargs) -> str:
    # This body never runs — GovernanceEngine blocks exec_code in SANDBOXED_TOOLS
    raise RuntimeError("exec_code bypassed governance — this should never happen")