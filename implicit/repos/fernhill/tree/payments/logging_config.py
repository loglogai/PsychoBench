import json
import logging


class JsonFormatter(logging.Formatter):
    def format(self, record):
        return json.dumps({"lvl": record.levelname, "msg": record.getMessage(), "mod": record.module})


def configure():
    h = logging.StreamHandler()
    h.setFormatter(JsonFormatter())
    logging.getLogger("refunds").addHandler(h)
