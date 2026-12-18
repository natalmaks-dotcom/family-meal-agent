"""Private, session-only Streamlit tester for the shared menu extractor."""

import os
from html import escape
from time import perf_counter

import streamlit as st

import menu

st.set_page_config(page_title="Menu recognition · Family Meal Agent", page_icon="🥕")
state = st.session_state
state.setdefault("generation", 0)


def clear_result():
    for key in ("result", "error", "duration"):
        state.pop(key, None)


def reset():
    clear_result()
    state.generation += 1


def recognize(data):
    clear_result()
    start = perf_counter()
    try:
        state.result = menu.extract(data)
    except menu.ApiFailure as exc:
        advice = {
            400: "Check the image and model configuration.",
            401: "Ask the app owner to check the server credentials.",
            403: "Ask the app owner to check Gemini permissions.",
            404: "Check that the configured model is available.",
            429: "The rate or quota limit was reached. Wait before retrying.",
        }.get(exc.http_status, "Gemini could not process the request. Try again later.")
        state.error = f"{advice} {exc}"
    except menu.RequestFailure:
        state.error = "Could not reach Gemini. Check the connection and try again."
    except menu.Failure:
        state.error = "No valid menu was returned. Check the image or try again."
    except Exception:  # noqa: BLE001 - keep third-party diagnostics server-side.
        state.error = "Recognition failed unexpectedly. Please try again later."
    finally:
        state.duration = perf_counter() - start


def show_menu(result):
    by_day = {meal.day: meal for meal in result.meals}
    uncertain = [day for day in menu.DAYS if by_day[day].status != "readable"]
    st.subheader("Weekly lunches")
    if uncertain:
        st.warning(
            "Check the highlighted entries against the image — " + ", ".join(uncertain)
        )
    rows = []
    for day in menu.DAYS:
        meal = by_day[day]
        label = meal.status.capitalize()
        if day in uncertain:
            label = f"<mark>{label}</mark>"
        rows.append(
            f"<tr><th scope='row'>{day}</th><td>{escape(meal.text) or '—'}</td>"
            f"<td>{escape(', '.join(meal.ingredients)) or '—'}</td><td>{label}</td></tr>"
        )
    st.html(
        "<div style='overflow-x:auto'><table style='width:100%;overflow-wrap:anywhere'>"
        "<thead><tr><th>Weekday</th><th>Lunch</th><th>Ingredients</th><th>Status</th>"
        "</tr></thead><tbody>" + "".join(rows) + "</tbody></table></div>"
    )
    with st.expander("Structured JSON"):
        st.json(result.model_dump())


st.caption("FAMILY MEAL AGENT  /  KINDERGARTEN")
st.title("Menu recognition")
st.write(
    "Upload an anonymized weekly menu. Check the German lunch descriptions against the original."
)
st.caption(f"Model · {menu.MODEL}  ·  One Gemini request per recognition or retry")
# Streamlit exports top-level secrets as server environment variables.
ready = bool(os.environ.get("GEMINI_API_KEY", "").strip())
if not ready:
    st.info(
        "Preview only. Recognition is disabled until the app owner configures server credentials."
    )

upload = st.file_uploader(
    "Menu image",
    type=["jpg", "jpeg", "png"],
    max_upload_size=14,
    key=f"upload_{state.generation}",
    on_change=clear_result,
)
data = None
if upload is not None:
    try:
        content = upload.getvalue()
        menu.image_part(content)
        data = content
    except menu.Failure:
        st.error("Choose a valid JPEG or PNG up to 14 MB and 25 megapixels.")

st.caption(
    "Only the recognition button sends your image to Gemini. Remove names, faces and identifying details before uploading."
)
action, reset_column = st.columns([3, 1])
with action:
    clicked = st.button(
        "Retry recognition" if "error" in state else "Recognize menu",
        type="primary",
        width="stretch",
        disabled=not ready or data is None or "result" in state,
    )
with reset_column:
    st.button("Reset", on_click=reset, width="stretch")
if clicked and ready and data is not None and "result" not in state:
    with st.spinner("Reading the menu…"):
        recognize(data)
    st.rerun()

if "duration" in state:
    st.caption(f"Recognition time · {state.duration:.2f} seconds")
if "error" in state:
    st.error(state.error)
if "result" in state:
    show_menu(state.result)
if data is not None:
    st.subheader("Image preview")
    st.image(data, width="stretch")
