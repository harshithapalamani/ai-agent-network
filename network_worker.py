
import argparse
import logging
import time

from dotenv import load_dotenv

load_dotenv()

from ai_engine import agents
from database import initialize_database
from network_platform import initialize_agent_registry, process_next_job

logger = logging.getLogger(__name__)


def run_worker(poll_interval=1.0, stop_event=None):
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    logger.info("Asama network worker starting")

    initialize_database()
    initialize_agent_registry(agents.copy())

    logger.info("Worker initialized. Waiting for queued jobs.")

    while stop_event is None or not stop_event.is_set():
        try:
            processed = process_next_job()

            if processed:
                logger.info("Successfully processed a network job")

        except Exception:
            logger.exception("Network worker encountered an error")

        if not processed if 'processed' in locals() else True:
            if stop_event is None:
                time.sleep(poll_interval)
            else:
                stop_event.wait(poll_interval)


def main():
    parser = argparse.ArgumentParser(description="Process agent-network jobs.")
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--poll-interval", type=float, default=1.0)
    args = parser.parse_args()

    if args.poll_interval < 0.1 or args.poll_interval > 60:
        parser.error("--poll-interval must be between 0.1 and 60 seconds")

    if args.once:
        initialize_database()
        initialize_agent_registry(agents.copy())
        process_next_job()
        return

    run_worker(args.poll_interval)


if __name__ == "__main__":
    main()
