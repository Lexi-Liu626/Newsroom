from fastapi import APIRouter

from app.api.routes import articles, demo, health, knowledge, tasks

api_router = APIRouter()
api_router.include_router(health.router)
api_router.include_router(tasks.router)
api_router.include_router(articles.router)\napi_router.include_router(knowledge.router)
api_router.include_router(demo.router)
