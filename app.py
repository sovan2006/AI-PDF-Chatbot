import html

import streamlit as st

from config import CHUNK_OVERLAP, CHUNK_SIZE, COLLECTION_NAME, SCORE_THRESHOLD, UPLOAD_DIRECTORY, VECTORSTORE_DIRECTORY
from services.document_service import DocumentService
from services.rag_service import RAGService

st.set_page_config(
    page_title="AI Knowledge Assistant",
    page_icon="🧠",
    layout="wide",
    initial_sidebar_state="expanded",
)


@st.cache_resource
def initialize_services():
    document_service = DocumentService(
        upload_directory=UPLOAD_DIRECTORY,
        vectorstore_directory=VECTORSTORE_DIRECTORY,
        collection_name=COLLECTION_NAME,
        chunk_size=CHUNK_SIZE,
        chunk_overlap=CHUNK_OVERLAP,
    )
    rag_service = RAGService(
        vector_store=document_service.vector_store,
        embedding_manager=document_service.embedding_manager,
    )
    return document_service, rag_service


try:
    doc_service, rag_service = initialize_services()
except Exception as error:
    st.error(f"Failed to initialize AI services: {html.escape(str(error))}")
    st.stop()


def get_indexed_chunk_count():
    try:
        return doc_service.vector_store.get_collection_count()
    except Exception:
        return 0


def get_document_options():
    try:
        return doc_service.vector_store.get_document_options()
    except Exception as error:
        st.error(f"Failed to load indexed documents: {html.escape(str(error))}")
        return {}


def render_sources(sources):
    if not sources:
        return

    with st.expander(f"📚 View Sources ({len(sources)})"):
        for index, source in enumerate(sources, start=1):
            file_name = str(source.get("file", "Unknown document"))
            page = str(source.get("page", "Unknown"))
            chunk_index = str(source.get("chunk_index", "Unknown"))
            similarity_score = source.get("similarity_score")
            hybrid_score = source.get("hybrid_score")

            # Use native Streamlit widgets (no unsafe_allow_html XSS vector)
            with st.container(border=True):
                st.markdown(f"**📄 Source {index}**")
                st.text(f"File: {file_name}")
                st.text(f"Page: {page}")
                st.text(f"Chunk: {chunk_index}")

            col1, col2 = st.columns(2)
            with col1:
                if similarity_score is not None:
                    st.metric("Semantic Similarity", f"{similarity_score:.4f}")
            with col2:
                if hybrid_score is not None:
                    st.metric("Hybrid RRF Score", f"{hybrid_score:.6f}")

            if index < len(sources):
                st.divider()


st.title("🧠 AI Knowledge Assistant")
st.write("Chat with your PDF documents using Retrieval-Augmented Generation.")
st.caption("⚡ Hybrid Retrieval · Dense + BM25 + RRF")
st.divider()

with st.sidebar:
    st.title("📚 Knowledge Base")
    st.caption("Upload and index PDF documents.")

    uploaded_files = st.file_uploader(
        "Upload PDF Documents",
        type=["pdf"],
        accept_multiple_files=True,
    )
    process_button = st.button("🚀 Process Documents", use_container_width=True, type="primary")
    st.divider()

    indexed_chunks = get_indexed_chunk_count()
    document_options = get_document_options()
    metric_col1, metric_col2 = st.columns(2)
    with metric_col1:
        st.metric("Chunks", indexed_chunks)
    with metric_col2:
        st.metric("PDFs", len(document_options))

    if indexed_chunks > 0:
        st.success("Knowledge base ready")
    else:
        st.info("Upload a PDF to begin")

    st.divider()
    st.subheader("🔎 Search Scope")
    selected_document = st.selectbox(
        "Select knowledge source",
        options=["All Documents", *document_options.keys()],
    )
    if selected_document == "All Documents":
        selected_source = None
        st.caption("🌐 Searching entire knowledge base")
    else:
        selected_source = document_options.get(selected_document)
        st.caption(f"📄 Searching: {selected_document}")

    st.divider()
    st.caption("Retrieval Engine")
    st.markdown(
        "**Hybrid Search**\n\n"
        "🧠 Dense Semantic Retrieval\n\n"
        "🔤 BM25 Keyword Retrieval\n\n"
        "🔀 Reciprocal Rank Fusion"
    )
    if st.button("🗑️ Clear Chat", use_container_width=True):
        st.session_state.messages = []
        st.rerun()

if process_button:
    if not uploaded_files:
        st.warning("Please upload at least one PDF document.")
    else:
        processing_results = []
        try:
            with st.spinner("Extracting, chunking and indexing PDFs..."):
                processing_results = [
                    doc_service.process_uploaded_file(uploaded_file)
                    for uploaded_file in uploaded_files
                ]
            indexed_count = sum(r.get("status") == "indexed" for r in processing_results)
            duplicate_count = sum(r.get("status") == "duplicate" for r in processing_results)
            if indexed_count:
                st.success(f"✅ {indexed_count} document(s) indexed.")
            if duplicate_count:
                st.warning(f"⚠️ {duplicate_count} duplicate document(s).")
            with st.expander("📊 Processing Details"):
                for result in processing_results:
                    st.subheader(f"📄 {result.get('filename', 'Unknown File')}")
                    status = result.get("status", "unknown")
                    st.write(f"**Status:** {status}")
                    if status == "indexed":
                        c1, c2, c3 = st.columns(3)
                        c1.metric("Pages", result.get("pages", 0))
                        c2.metric("Chunks", result.get("chunks", 0))
                        c3.metric("Embeddings", result.get("embeddings", 0))
                    elif status == "duplicate":
                        st.info(result.get("message", "Document already indexed."))
                    st.divider()
            st.rerun()
        except Exception as error:
            st.error(f"Document processing failed: {html.escape(str(error))}")

if "messages" not in st.session_state:
    st.session_state.messages = []

if not st.session_state.messages:
    st.info(
        "👋 **Your AI knowledge assistant is ready.**\n\n"
        "Upload PDF documents, select your search scope, and ask questions about the document content."
    )

for message in st.session_state.messages:
    with st.chat_message(message["role"]):
        st.markdown(message["content"])
        render_sources(message.get("sources", []))

question = st.chat_input("Ask a question about your documents...")
if question:
    st.session_state.messages.append({"role": "user", "content": question})
    with st.chat_message("user"):
        st.markdown(question)

    try:
        with st.chat_message("assistant"):
            with st.spinner("🔎 Running hybrid retrieval..."):
                result = rag_service.ask_question(
                    question=question,
                    top_k=5,
                    score_threshold=SCORE_THRESHOLD,
                    source_filter=selected_source,
                )
            if isinstance(result, dict):
                answer = result.get("answer", "I could not generate an answer.")
                sources = result.get("sources", [])
            else:
                answer = str(result)
                sources = []
            st.markdown(answer)
            render_sources(sources)
        st.session_state.messages.append({"role": "assistant", "content": answer, "sources": sources})
    except Exception as error:
        st.error(f"Failed to generate answer: {html.escape(str(error))}")
