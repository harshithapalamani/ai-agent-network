
import logging
from threading import Thread


def post_worker_init(worker):
    from network_worker import run_worker

    logger = logging.getLogger("gunicorn.error")
    logger.info("Starting Asama background worker")

    worker.asama_network_worker = Thread(
        target=run_worker,
        name="asama-network-worker",
        daemon=True,
    )

    worker.asama_network_worker.start()
    logger.info("Asama background worker thread started")
