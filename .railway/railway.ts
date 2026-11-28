import { defineRailway, github, image, preserve, project, service, volume } from "railway/iac";

export default defineRailway((ctx) => {
  if (!ctx.isEnvironment("staging") || !ctx.projectId || !ctx.projectName || !ctx.environmentId
      || ctx.projectId !== process.env.FLOWER_RAILWAY_PROJECT_ID) {
    throw new Error("Link the dedicated AI FLOWER Railway staging project and environment.");
  }
  const repo = process.env.FLOWER_RAILWAY_GITHUB_REPO;
  const branch = process.env.FLOWER_RAILWAY_GITHUB_BRANCH;
  if (!repo || !/^[\w.-]+\/[\w.-]+$/.test(repo) || !branch) {
    throw new Error("Set the approved staging GitHub repository and branch.");
  }

  const region = "asia-southeast1-eqsg3a";
  const placement = { replicas: { [region]: 1 } };
  const dockerfile = { builder: "DOCKERFILE" } as const;
  const dbVolume = volume("flower-staging-postgres-data", { region, sizeMB: 5120 });
  const mediaVolume = volume("flower-staging-media", { region, sizeMB: 2048 });
  const db = service("flower-staging-postgres", {
    ...placement,
    source: image("pgvector/pgvector:0.8.7-pg16-trixie"),
    start: "sh -ec 'grep -q \" /var/lib/postgresql/data \" /proc/self/mountinfo; exec docker-entrypoint.sh postgres'",
    deploy: { sleepApplication: false },
    volumeMounts: { "/var/lib/postgresql/data": dbVolume },
    env: {
      PGDATA: "/var/lib/postgresql/data/pgdata",
      POSTGRES_DB: "ai_flower_staging",
      POSTGRES_USER: "flower_staging_admin",
      POSTGRES_PASSWORD: preserve(),
    },
  });
  const api = service("flower-staging-api", {
    ...placement,
    source: github(repo, { branch, rootDirectory: "/backend" }),
    build: dockerfile,
    start: "python -m app.railway_staging serve",
    preDeploy: "python -m app.railway_staging check-schema",
    deploy: { sleepApplication: false, preDeployTimeoutSeconds: 120 },
    healthcheck: "/ready",
    healthcheckTimeout: 120,
    volumeMounts: { "/srv/ai-flower-media": mediaVolume },
    env: {
      PORT: "8000",
      APP_ENV: "production",
      FLOWER_STAGING_PROJECT_ID: ctx.projectId,
      FLOWER_STAGING_ENVIRONMENT_ID: ctx.environmentId,
      STAGING_DATABASE_HOST: db.env.RAILWAY_PRIVATE_DOMAIN,
      DATABASE_URL: preserve(),
      JWT_SECRET: preserve(),
      DELIVERY_OTP_SECRET: preserve(),
      DELIVERY_OTP_LEGACY_SECRET: preserve(),
      MEDIA_ROOT: "/srv/ai-flower-media",
      CORS_FRONTEND_ORIGINS: "",
      DEMO_OTP_SINK_ENABLED: "false",
      ROAD_DISTANCE_PROVIDER: preserve(),
      VIETMAP_API_KEY: preserve(),
      GRAB_WEBHOOK_SECRET: preserve(),
      RECOVERY_MODE: preserve(),
      EMAIL_PROVIDER: preserve(),
      EMAIL_FROM: preserve(),
      RESEND_API_KEY: preserve(),
      SMTP_HOST: preserve(),
      SMTP_PORT: preserve(),
      SMTP_USERNAME: preserve(),
      SMTP_PASSWORD: preserve(),
      MAIL_FROM: preserve(),
    },
  });
  const frontend = service("flower-staging-frontend", {
    ...placement,
    source: github(repo, { branch, rootDirectory: "/frontend" }),
    build: dockerfile,
    deploy: { sleepApplication: false },
    healthcheck: "/frontend-health",
    healthcheckTimeout: 90,
    env: {
      PORT: "8080",
      BACKEND_UPSTREAM: "flower-staging-api.railway.internal:8000",
    },
  });

  return project(ctx.projectName, { resources: [db, api, frontend, dbVolume, mediaVolume] });
});
