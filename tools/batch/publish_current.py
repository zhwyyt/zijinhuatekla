"""Formal publish stage. Implementation: zijinhua_tekla.t3.publish.publish_current."""
import sys

from zijinhua_tekla.t3.publish import publish_current

if __name__ == "__main__":
    publish_current(sys.argv[1])
