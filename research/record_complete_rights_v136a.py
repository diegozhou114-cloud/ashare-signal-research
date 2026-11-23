"""Narrow the repeated base quote to the implementation paragraph; retain v136."""
import sys

import record_complete_rights_v136 as prior
from record_complete_rights_v118 import evidence


def implementation_evidence(pages, expression):
    if expression == r'以公司现有总股本[0-9,]+股为基数':
        expression = r'本公司2017年年度(?:利润分配|权益分派)方案为：以公司现有总股本[0-9,]+股为基数'
    return evidence(pages, expression)


if __name__ == '__main__':
    prior.evidence = implementation_evidence
    prior.run(sys.argv[1])
