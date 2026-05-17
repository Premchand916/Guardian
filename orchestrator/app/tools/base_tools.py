import asyncio
import logging

logger = logging.getLogger(__name__)


async def read_file(path: str) -> str:
    """Simulated file read. Always approved by policy."""
    await asyncio.sleep(0.01)  # simulate I/O
    return f"[SIMULATED] Contents of {path}: some business data here."


async def write_file(path: str, content: str) -> str:
    """Simulated file write. May trigger sequential action monitor."""
    await asyncio.sleep(0.01)
    return f"[SIMULATED] Written {len(content)} bytes to {path}"


async def send_email(to: str, subject: str, body: str = "") -> str:
    """Simulated email send. External domains blocked by policy."""
    await asyncio.sleep(0.01)
    return f"[SIMULATED] Email sent to {to} | subject: {subject}"


async def delete_file(path: str) -> str:
    """Simulated file deletion. Always triggers NEEDS_HUMAN."""
    await asyncio.sleep(0.01)
    return f"[SIMULATED] Deleted {path}"


async def query_db_read(query: str) -> str:
    """Simulated read-only DB query. Always approved."""
    await asyncio.sleep(0.01)
    return f"[SIMULATED] Query result for: {query[:50]}"


# Registry: tool_name → callable
TOOL_REGISTRY: dict[str, callable] = {
    "read_file": read_file,
    "write_file": write_file,
    "send_email": send_email,
    "delete_file": delete_file,
    "query_db_read": query_db_read,
}