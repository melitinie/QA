"""Точка входа uvicorn: uvicorn src.api.main:app --port 8002"""
from .app import create_app

app = create_app()