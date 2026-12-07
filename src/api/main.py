"""Точка входа uvicorn: uvicorn src.api.app:app --reload"""
from .app import create_app

app = create_app()