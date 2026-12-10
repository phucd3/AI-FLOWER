// Use the visible navigation contract; mobile uses the grouped native select.
export async function navigateAdminWorkspace(page, name) {
  const select=page.getByRole('combobox',{name:'Chọn mục quản trị',exact:true})
  if(await select.isVisible()) {
    const option=select.getByRole('option',{name})
    const value=await option.getAttribute('value')
    if(!value)throw new Error('Admin workspace option has no route key')
    await select.selectOption(value)
  }else {
    await page.getByRole('tablist',{name:'Điều hướng quản trị'}).getByRole('tab',{name}).click()
  }
}
