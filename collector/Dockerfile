FROM python:3.13-slim
RUN pip install --no-cache-dir pyenphase==6.2.1 "psycopg[binary]>=3.2,<4"
COPY monitor.py /monitor.py
COPY schema.sql /schema.sql
CMD ["python", "-u", "/monitor.py"]
