FROM gamcp-onboarding:local
USER 0:0
RUN mkdir /ipc && chown 48063:48063 /ipc && chmod 0770 /ipc
COPY worker.py /app/.venv/lib/python3.14/site-packages/gamcp/hub/worker.py
COPY gateway.py custody.py /pickup/
COPY site/ /pickup/site/
USER 48063:48063
