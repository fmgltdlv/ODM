# NodeODM running on ODM-o, so WebODM can send it jobs.
# Build the odm-o image first (see docs/build-odm-o.md).
ARG BASE=odm-o
FROM ${BASE}

ENV NVM_DIR=/usr/local/nvm NODE_VERSION=14
WORKDIR /var/www
# NodeODM 3.6.2
ADD https://github.com/OpenDroneMap/NodeODM.git#d45bc41b0c7a51e7f3796035f3bc238e9e01d0a2 /var/www
COPY run.sh /code/run.sh

# procps: NodeODM needs ps to stop a cancelled job
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates procps \
    && bash install_deps.sh \
    && ln -s /code/SuperBuild/install/bin/entwine /usr/bin/entwine \
    && ln -s /var/www/node.sh /usr/bin/node \
    && chmod +x /code/run.sh node.sh scripts/postprocess.sh \
    && mkdir -p tmp data \
    && rm -rf /var/lib/apt/lists/*

# Fails the build if NodeODM cannot read ODM-o's options
RUN /code/scripts/docker-entrypoint.sh node index.js --powercycle

EXPOSE 3000
# ODM-o's own entrypoint (inherited) sets up its environment first
CMD ["node", "/var/www/index.js"]
