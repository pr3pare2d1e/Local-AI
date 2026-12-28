FROM python:3.12-slim@sha256:df5f432ededef71dda688441d1e57f631b2427541ac6cce5cf65da41745d3f76 AS loader
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 AWS_EC2_METADATA_DISABLED=true
WORKDIR /app
COPY requirements.lock .
RUN openssl version && pip install --disable-pip-version-check --only-binary=:all: --no-cache-dir --require-hashes -r requirements.lock && \
    pip check && install -d -o 10001 -g 10001 /cache
COPY model_store.py setup.py ./
USER 10001:10001
ENTRYPOINT ["python", "/app/model_store.py"]

FROM chrislusf/seaweedfs:4.59@sha256:99e4fa17c0e5e449e75faa67957a6216b4c342f9c5ab868474c25d5f028c3aef AS storage
USER root
RUN chown -R 10001:10001 /data
USER 10001:10001
ENTRYPOINT ["/usr/bin/weed", "-logtostderr=true", "server"]
CMD ["-ip=127.0.0.1", "-ip.bind=127.0.0.1", "-dir=/data", "-s3", "-s3.port=8334", "-s3.ip.bind=127.0.0.1", "-s3.port.lance=0", "-s3.port.iceberg=0", "-s3.config=/auth/s3.json", "-s3.iam=false", "-s3.autoCreateBucket=false"]

FROM nginx:alpine@sha256:25a0ee122bb000ec1286aa01f6dd34c8e01fb1a2c730e723398c513093cdc2c8 AS proxy
COPY nginx.conf /etc/nginx/nginx.conf
USER 10001:10001
ENTRYPOINT ["nginx", "-g", "daemon off;"]
