from fastapi import APIRouter, Depends

from app.api.auth import current_user, demo_access, task_access
from app.api.routes import articles, auth, demo, health, knowledge, tasks

api_router = APIRouter()
api_router.include_router(health.router)
api_router.include_router(auth.router)
api_router.include_router(tasks.router, dependencies=[Depends(task_access)])
api_router.include_router(articles.router, dependencies=[Depends(task_access)])
api_router.include_router(knowledge.router, dependencies=[Depends(current_user)])
api_router.include_router(demo.router, dependencies=[Depends(demo_access)])
