FROM gamcp-production:fcb07a54b136
USER root
RUN groupadd --gid 48063 gamcp-executor && \
    useradd --uid 48063 --gid 48063 --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin gamcp-executor
COPY membership.py import_profile.py /app/
USER 48063:48063
ENTRYPOINT ["/app/.venv/bin/python", "/app/membership.py"]
CMD ["inspect"]
