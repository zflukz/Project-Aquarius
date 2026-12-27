"""Common result of every planner."""
from dataclasses import dataclass, field


@dataclass
class PlanResult:
    algo: str
    paths: list                                   # per drone: [(north, east), ...] metres from drone 0 home
    summary: list = field(default_factory=list)   # human-readable lines (printed + shown in the web log)
    warnings: list = field(default_factory=list)

    def print(self):
        for line in self.summary:
            print(line)
        for w in self.warnings:
            print(f"  WARNING: {w}")
