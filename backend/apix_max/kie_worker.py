"""Explicit one-shot Market worker. No live dispatch or recovery approved."""
import os
import httpx
from .db import Store
from .generation_worker import cycle_once
from .kie_market import MarketAdapter
from .kie_runtime import KieRuntime
from .media import MediaStore


def main():
    print('MAX KIE live worker disabled; offline contract only (Neironych-only product)')
    return

if __name__=='__main__':main()
