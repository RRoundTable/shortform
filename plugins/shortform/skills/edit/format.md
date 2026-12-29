# 편집안

edit.json 예시

```json
{
  "cuts": [{"start": 8, "end": 10, "x": 0.5}, {"start": 1, "end": 5, "x": 0.35}],
  "captions": [{"start": 0.1, "end": 1.9, "text": "첫 문장", "y": 0.65}],
  "style": {"font": "Apple SD Gothic Neo", "size": 70, "color": "FFFFFF", "y": 0.69, "outline": 5},
  "gain": 0
}
```

- cuts의 start와 end는 원본 초다. 각 컷은 최소 0.1초다. x는 가로로 남는 영역의 크롭 위치다. 0은 왼쪽, 0.5는 중앙, 1은 오른쪽이다. 상하는 중앙에 맞춘다.
- captions는 편집 후 초다. 컷을 바꾸면 다시 맞춘다. transcript.json이 있으면 `captions`가 현재 컷에 맞춰 자막 후보를 출력한다. 검토한 뒤 captions 배열에 넣는다. 이전에 고친 문구는 보존한다. 대사가 없으면 빈 배열을 쓴다.
- style의 size와 outline은 1080×1920 기준, color는 # 없는 RGB, y는 화면 위에서 잰 자막 중심 비율이다. 개별 자막 y가 우선한다. 설치된 한글 폰트를 고르고 긴 자막은 줄을 나눈다. gain은 원음 증감량(dB)이다.
- sample의 시작 위치는 편집 후 초다. 원본과 프로젝트 파일은 로컬에 둔다. 진행 중인 편집안을 교체할 때 저장하지 않은 변경은 별도로 백업한다.

## 영어 자막

- 영어 단독은 `{"start":0,"end":2,"text":"That's it for today."}`로 쓴다.
- 병기는 `{"start":0,"end":2,"text":"오늘은 여기까지","en":"That's it for today."}`로 쓴다. 영어는 한국어 아래에 본문 크기의 80%로 표시된다. y는 두 줄을 합친 블록의 중심이다.
- `srt 원본.srt`는 원본 기준 UTF-8 SRT를 현재 컷에 맞춰 JSON 배열로 출력한다. 편집안을 자동으로 덮어쓰지 않는다. SRT는 단어별 시각이 없어 컷 경계에서 시간만 잘리고 문구 전체가 남는다. 잘린 대사와 겹친 자막을 확인하고 적용한다.
