# مأوى في حاوية: بايثون + ffmpeg، والحالة على فوليوم.
# docker build -t maawa .
# docker run -d --name maawa --restart unless-stopped \
#   -e MAAWA_TG_TOKEN=... -e MAAWA_OWNER_ID=... -e MONTAGE_TOKEN=... \
#   -v maawa-data:/data maawa
FROM python:3.12-slim

# ffmpeg للبوتات، nodejs لو حبيت تشغّل بوتات Node (اختياري، شيله لو مش محتاجه)
RUN apt-get update \
 && apt-get install -y --no-install-recommends ffmpeg nodejs ca-certificates \
 && rm -rf /var/lib/apt/lists/*

# لغات تانية: شيل الكومنت عن اللي محتاجه (بيزود حجم الصورة)
# RUN apt-get update && apt-get install -y --no-install-recommends \
#       php-cli ruby golang-go default-jdk-headless \
#  && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# الحالة (قاعدة البيانات + مجلدات البوتات) في مكان واحد، والفوليوم عليه
ENV MAAWA_DATA=/data \
    MONTAGE_WORK=/tmp/montage \
    PORT=8080 \
    PYTHONUNBUFFERED=1 \
    PYTHONIOENCODING=utf-8

RUN mkdir -p /data && useradd -r -m -u 10001 maawa && chown -R maawa:maawa /data /app
USER maawa
EXPOSE 8080
# VOLUME مقصودة مش موجودة: Railway بيرفضها (بيقول استخدم Railway Volumes).
# على دوكر عادي: docker run -v maawa-data:/data ...

# مأوى هو العملية الأساسية، في المقدمة، وبيموت مع الحاوية
CMD ["python3", "run.py"]
