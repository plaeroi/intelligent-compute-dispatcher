"""Installed explicitly as a trusted plugin; never loaded from a job file."""

from icd.workloads import Workload, checkpoint


def run(parameters):
    checkpoint()
    return {"sum": sum(range(parameters["count"]))}


def workload():
    return Workload({"count": 10}, {"count": 1000000}, run, "1.0.0")
