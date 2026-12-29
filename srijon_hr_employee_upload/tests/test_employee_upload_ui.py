import base64

from odoo.tests import HttpCase, tagged

from .test_employee_upload import EmployeeUploadCommon, make_xlsx

STEPS = """
(async () => {
    const wait = async (find, what) => {
        for (let i = 0; i < 150; i++) {
            const found = find();
            if (found) { return found; }
            await new Promise((resolve) => setTimeout(resolve, 100));
        }
        throw new Error("Not found: " + what);
    };
    const button = (text) => () => [...document.querySelectorAll(".o_employee_upload button")].find((b) => b.textContent.trim().startsWith(text));
    const input = await wait(() => document.querySelector(".o_employee_upload input[type=file]"), "file input");
    const bytes = Uint8Array.from(atob("%s"), (c) => c.charCodeAt(0));
    const files = new DataTransfer();
    files.items.add(new File([bytes], "list.xlsx"));
    input.files = files.files;
    input.dispatchEvent(new Event("change"));
    (await wait(button('Use "Sewing Test"'), "suggestion")).click();
    (await wait(button("Save 30 employees"), "save")).click();
    await wait(() => document.querySelector(".o_employee_upload .progress-bar"), "progress bar");
    await wait(() => document.querySelector(".o_employee_upload .alert-success"), "all done");
    console.log("test successful");
})().catch((error) => console.error(error.message));
"""


@tagged('post_install', '-at_install', '-standard', 'srijon_ui')
class TestEmployeeUploadUi(EmployeeUploadCommon, HttpCase):

    def test_upload_fix_and_save(self):
        rows = [self.row(name=f'Browser Worker {i}', section='Swing Test') for i in range(30)]
        content = base64.b64encode(make_xlsx([self.HEADERS, *rows])).decode()
        self.browser_js('/odoo/upload-employees', STEPS % content, login='admin', timeout=90)
        self.assertEqual(self.Employee.search_count([('name', 'like', 'Browser Worker')]), 30)
