# TCGA-A8-A09E 公开病理证据索引

## 病理报告与样本登记

NCI GDC 的病理报告文件 `9ac45736-4643-47cf-b8d3-30d81c1267ba` 对应病例 `TCGA-A8-A09E`。报告文件的 `associated_entities` 中登记了样本 `TCGA-A8-A09E-01A`。样本的 `pathology_report_uuid` 与报告文件名中的 `C55B6F4B-1248-4FBF-83C2-B0A1B33DEA03` 一致，这是文件名中的编号。病理开发库记录的报告证据位置为第 1 页。

来源 [GDC 报告元数据](https://api.gdc.cancer.gov/files/9ac45736-4643-47cf-b8d3-30d81c1267ba?expand=associated_entities,cases)

## 切片登记与图像文件关联

切片 `TCGA-A8-A09E-01A-01-TS1` 的登记 UUID 是 `cd6ea8c1-5427-4be5-9ccf-8fdc40249000`。图像文件 `7681299e-290a-41cb-8f75-d63a0af4e77f` 的 `associated_entities` 指向该切片。报告和图像文件均可沿 GDC 登记追溯到样本 `TCGA-A8-A09E-01A`。报告正文与这张具体切片的对应关系仍待人工核实。

来源 [GDC 切片文件元数据](https://api.gdc.cancer.gov/files/7681299e-290a-41cb-8f75-d63a0af4e77f?expand=associated_entities,cases.samples)

## 组织材料编号差异与复核结论

GDC 将切片 `TCGA-A8-A09E-01A-01-TS1` 列在 `TCGA-A8-A09E-01A-11` 这份组织材料登记的 `slides` 下。组织材料登记号末段是 `11`，切片编号中的对应段是 `01`。两种来源表达存在差异，链路在该处应标为待人工核实。现有公开记录可支持报告与样本、切片与图像文件两段登记关系，无法确认医院蜡块编号和跨院交接事实。

来源 [GDC 病例及组织材料登记](https://api.gdc.cancer.gov/cases/dfefb76a-ec6b-4cd2-9d45-2e1e4befc7ea?expand=samples.portions.slides)
