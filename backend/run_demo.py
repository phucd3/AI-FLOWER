import os
import uvicorn

if __name__ == '__main__':
    env_file = os.path.join(os.path.dirname(__file__), '.env.demo')
    if os.path.exists(env_file):
        with open(env_file, 'r', encoding='utf-8') as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith('#') and '=' in line:
                    k, v = line.split('=', 1)
                    os.environ[k.strip()] = v.strip()

    uvicorn.run("app.main:app", host="127.0.0.1", port=8001, log_level="info")
