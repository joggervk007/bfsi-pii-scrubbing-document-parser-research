import logging

logger=logging.getLogger("Scrubbing service")
logger.setLevel(logging.DEBUG)

console=logging.StreamHandler()
console.setLevel(logging.INFO)
formatter=logging.Formatter("%(asctime)s-%(levelname)s-%(message)s")
console.setFormatter(formatter)

logger.addHandler(console)

