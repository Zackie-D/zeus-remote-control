"""Small reproducible CUDA inference test, no external model or dataset."""

import torch
import torchvision

print(
    "PyTorch",
    torch.__version__,
    "torchvision",
    torchvision.__version__,
    "CUDA",
    torch.version.cuda,
)
assert torch.cuda.is_available(), "CUDA is unavailable"
print(torch.cuda.get_device_name(), torch.cuda.get_device_capability())
torch.manual_seed(7)
model = torch.nn.Sequential(
    torch.nn.Linear(128, 256), torch.nn.GELU(), torch.nn.Linear(256, 16)
).eval()
test = torch.randn(8, 128)
with torch.inference_mode():
    expected = model(test)
    output = model.to("cuda")(test.to("cuda"))
    torch.testing.assert_close(output.cpu(), expected, atol=1e-5, rtol=1e-4)
print("PASS: CUDA and CPU outputs agree", list(output.shape))
