"""Streamlit-чат-интерфейс для RAG-системы вуза.

Запуск: streamlit run src/frontend/app.py
Бэкенд: uvicorn src.api.main:app (см. API_URL).
"""
from __future__ import annotations

from urllib.parse import urlparse

import httpx
import streamlit as st

from src.common.config import get_settings

__version__ = "0.1.0"


@st.cache_resource
def api_base() -> str:
    return get_settings().api_url


def port_conflict_message(base: str) -> str | None:
    """Подсказка, если Streamlit и API заняли один и тот же порт."""
    api_port = urlparse(base).port
    try:
        streamlit_port = int(st.get_option("server.port"))
    except (TypeError, ValueError):
        return None
    if api_port and streamlit_port and api_port == streamlit_port:
        return (
            f"API и Streamlit запущены на одном порту {api_port}. "
            "Остановите Streamlit и запустите его на 8501: "
            "`streamlit run src/frontend/app.py --server.port 8501`. "
            "API должен остаться на 8002."
        )
    return None


def ask_api(question: str, base: str) -> dict:
    payload = {"question": question}
    with httpx.Client(timeout=90.0) as client:
        response = client.post(f"{base}/chat", json=payload)
        response.raise_for_status()
        return response.json()


def render_sources(data: dict) -> None:
    sources = data.get("sources") or []
    if not sources:
        if data.get("sql"):
            st.caption("Ответ построен по базе образовательных программ (SQL), без фрагментов документов.")
        else:
            st.caption("Источники не найдены — ответил ассистент на собственном знании не может. Проверьте базу знаний.")
        return
    with st.expander(f"Источники ({len(sources)})"):
        for i, src in enumerate(sources, start=1):
            title = src.get("title") or "Документ"
            distance = src.get("distance")
            st.markdown(
                f"**[{i}] {title}**  ·  близость {1.0 - distance:.0%}" if distance is not None
                else f"**[{i}] {title}**"
            )
            st.markdown(src["url"])
            st.divider()


_ROUTE_LABELS = {
    "rag": "по документам (RAG)",
    "sql": "по базе образовательных программ (SQL)",
    "hybrid": "документы (RAG) + база программ (SQL)",
}


def render_route(data: dict) -> None:
    route = data.get("route")
    if not route:
        return
    label = _ROUTE_LABELS.get(route, route)
    st.caption(f"Маршрут: {label}")
    if data.get("sql"):
        with st.expander("SQL-запрос"):
            st.code(data["sql"], language="sql")
    if data.get("sql_error"):
        st.warning(f"SQL: {data['sql_error']}")


def main() -> None:
    st.set_page_config(page_title="Справочный ассистент вуза", page_icon="🎓")
    st.title("🎓 Справочный ассистент университета")
    st.caption(
        "Отвечает по официальным документам и базе образовательных программ."
        " Каждый ответ сопровождается ссылкой на первоисточник или SQL-запросом."
    )

    if "messages" not in st.session_state:
        st.session_state.messages = []

    base = api_base()
    conflict = port_conflict_message(base)
    if conflict:
        st.error(conflict)
        st.stop()

    st.sidebar.header("Настройки")
    st.sidebar.info(f"API: {base}")

    for message in st.session_state.messages:
        with st.chat_message(message["role"]):
            st.markdown(message["content"])
            if message["role"] == "assistant" and message.get("data"):
                render_route(message["data"])
                render_sources(message["data"])

    if question := st.chat_input("Задайте вопрос о правилах вуза..."):
        st.session_state.messages.append({"role": "user", "content": question})
        with st.chat_message("user"):
            st.markdown(question)

        with st.chat_message("assistant"):
            placeholder = st.empty()
            placeholder.markdown("Ищу ответ в документах...")
            try:
                data = ask_api(question, base)
            except httpx.HTTPError as exc:
                placeholder.error(f"Не удалось связаться с бэкендом: {exc}")
                return
            answer = data.get("answer", "")
            placeholder.markdown(answer)
            render_route(data)
            if data.get("sources"):
                render_sources(data)
            st.session_state.messages.append(
                {"role": "assistant", "content": answer, "data": data}
            )


if __name__ == "__main__":
    main()