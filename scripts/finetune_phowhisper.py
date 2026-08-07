"""Fine-tune PhoWhisper trên dataset ViMD để cải thiện giọng miền Trung / Tây Nguyên.

YÊU CẦU: GPU (Google Colab T4 miễn phí là đủ cho model small). KHÔNG chạy nổi trên CPU.

Cách dùng trên Google Colab:
    !git clone <repo-cua-ban> && cd <repo>
    !pip install -q transformers datasets accelerate evaluate jiwer soundfile librosa ctranslate2
    !python scripts/finetune_phowhisper.py --region Central --epochs 3 --max-samples 1500

    # Sau khi train xong, convert sang CTranslate2 để dùng với faster-whisper:
    !ct2-transformers-converter --model ./phowhisper-vimd --output_dir ./phowhisper-vimd-ct2 \
        --quantization float16 --copy_files tokenizer_config.json preprocessor_config.json

    # Tải thư mục phowhisper-vimd-ct2 về máy, rồi trong .env đặt:
    # WHISPER_MODEL_SIZE=./models/phowhisper-vimd-ct2

Gợi ý: train thêm đủ 3 miền (--region all) với vài epoch giúp model không bị quên giọng Bắc/Nam.
"""

import argparse
from dataclasses import dataclass

import evaluate
import torch
from datasets import Audio, load_dataset
from transformers import (
    Seq2SeqTrainer,
    Seq2SeqTrainingArguments,
    WhisperForConditionalGeneration,
    WhisperProcessor,
)

DATASET_ID = "nguyendv02/ViMD_Dataset"

# Các tỉnh Tây Nguyên (nằm trong nhóm region=Central của ViMD)
HIGHLAND_PROVINCES = {"KonTum", "GiaLai", "DakLak", "DakNong", "LamDong"}


@dataclass
class DataCollator:
    processor: WhisperProcessor

    def __call__(self, features: list[dict]) -> dict:
        input_features = [{"input_features": f["input_features"]} for f in features]
        batch = self.processor.feature_extractor.pad(input_features, return_tensors="pt")

        label_features = [{"input_ids": f["labels"]} for f in features]
        labels_batch = self.processor.tokenizer.pad(label_features, return_tensors="pt")
        labels = labels_batch["input_ids"].masked_fill(labels_batch.attention_mask.ne(1), -100)
        batch["labels"] = labels
        return batch


def main() -> None:
    parser = argparse.ArgumentParser(description="Fine-tune PhoWhisper trên ViMD")
    parser.add_argument("--base-model", default="vinai/PhoWhisper-small")
    parser.add_argument("--region", default="Central", choices=["North", "Central", "South", "all"])
    parser.add_argument("--highland-only", action="store_true", help="Chỉ train trên 5 tỉnh Tây Nguyên")
    parser.add_argument("--epochs", type=int, default=3)
    parser.add_argument("--batch-size", type=int, default=8)
    parser.add_argument("--max-samples", type=int, default=0, help="0 = dùng toàn bộ")
    parser.add_argument("--output", default="./phowhisper-vimd")
    args = parser.parse_args()

    processor = WhisperProcessor.from_pretrained(args.base_model, language="vi", task="transcribe")
    model = WhisperForConditionalGeneration.from_pretrained(args.base_model)
    model.generation_config.language = "vi"
    model.generation_config.task = "transcribe"

    dataset = load_dataset(DATASET_ID)
    train_ds, eval_ds = dataset["train"], dataset["valid"]

    if args.region != "all":
        train_ds = train_ds.filter(lambda r: r == args.region, input_columns="region")
        eval_ds = eval_ds.filter(lambda r: r == args.region, input_columns="region")
    if args.highland_only:
        train_ds = train_ds.filter(lambda p: p in HIGHLAND_PROVINCES, input_columns="province_name")
        eval_ds = eval_ds.filter(lambda p: p in HIGHLAND_PROVINCES, input_columns="province_name")
    if args.max_samples:
        train_ds = train_ds.select(range(min(args.max_samples, len(train_ds))))
        eval_ds = eval_ds.select(range(min(args.max_samples // 10 or 1, len(eval_ds))))

    train_ds = train_ds.cast_column("audio", Audio(sampling_rate=16000))
    eval_ds = eval_ds.cast_column("audio", Audio(sampling_rate=16000))

    def prepare(example: dict) -> dict:
        audio = example["audio"]
        example["input_features"] = processor.feature_extractor(
            audio["array"], sampling_rate=16000
        ).input_features[0]
        example["labels"] = processor.tokenizer(example["text"]).input_ids
        return example

    columns = train_ds.column_names
    train_ds = train_ds.map(prepare, remove_columns=columns, num_proc=2)
    eval_ds = eval_ds.map(prepare, remove_columns=columns, num_proc=2)

    wer_metric = evaluate.load("wer")

    def compute_metrics(pred) -> dict:
        label_ids = pred.label_ids
        label_ids[label_ids == -100] = processor.tokenizer.pad_token_id
        pred_str = processor.batch_decode(pred.predictions, skip_special_tokens=True)
        label_str = processor.batch_decode(label_ids, skip_special_tokens=True)
        return {"wer": wer_metric.compute(predictions=pred_str, references=label_str)}

    training_args = Seq2SeqTrainingArguments(
        output_dir=args.output,
        per_device_train_batch_size=args.batch_size,
        gradient_accumulation_steps=2,
        learning_rate=1e-5,
        warmup_ratio=0.1,
        num_train_epochs=args.epochs,
        fp16=torch.cuda.is_available(),
        eval_strategy="epoch",
        save_strategy="epoch",
        predict_with_generate=True,
        load_best_model_at_end=True,
        metric_for_best_model="wer",
        greater_is_better=False,
        logging_steps=25,
        report_to="none",
    )

    trainer = Seq2SeqTrainer(
        model=model,
        args=training_args,
        train_dataset=train_ds,
        eval_dataset=eval_ds,
        data_collator=DataCollator(processor),
        compute_metrics=compute_metrics,
        processing_class=processor.feature_extractor,
    )

    trainer.train()
    trainer.save_model(args.output)
    processor.save_pretrained(args.output)
    print(f"Đã lưu model vào {args.output}. Bước tiếp theo: convert sang ct2 (xem docstring).")


if __name__ == "__main__":
    main()
