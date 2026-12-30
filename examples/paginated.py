"""Resume a paginated read from the last yielded row id."""

from wiseretry import RetryState
from wiseretry.stream import retry_iter
from wiseretry.testing import fast_retries

ROWS = [{"id": 1, "name": "ada"}, {"id": 2, "name": "alan"}, {"id": 3, "name": "grace"}]
opens = {"n": 0}


def log_retry(state: RetryState) -> None:
    """Print the drop and the row id that the next attempt will resume after."""
    print(f"retry {state.attempt}: page dropped after id={state.checkpoint}")


def open_rows(after_id: int | None) -> object:
    """Yield rows after ``after_id``. The first attempt drops after row 2."""
    opens["n"] += 1
    start = 0 if after_id is None else after_id
    for row in ROWS:
        if row["id"] <= start:
            continue
        yield row
        if opens["n"] == 1 and row["id"] == 2:
            raise ConnectionError("page dropped")


if __name__ == "__main__":
    with fast_retries():
        rows = retry_iter(
            open_rows,
            on=ConnectionError,
            checkpoint=lambda row: row["id"],
            identity=lambda row: row["id"],
            attempts=3,
            timeout=5,
            logger=False,
            jitter="none",
            base=0,
            before_sleep=log_retry,
        )
        print([row["name"] for row in rows])
