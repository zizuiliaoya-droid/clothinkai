import {Checkbox, Form, Input} from "antd";

export function RepeatCooperationFields() {
  return <>
    <Form.Item name="repeat_cooperation" valuePropName="checked"><Checkbox>已完结历史的再次合作</Checkbox></Form.Item>
    <Form.Item noStyle shouldUpdate={(a, b) => a.repeat_cooperation !== b.repeat_cooperation}>
      {({getFieldValue}) => getFieldValue("repeat_cooperation") ? <Form.Item name="repeat_reason" label="本轮再次合作说明" rules={[{required: true, whitespace: true, message: "请填写再次合作说明"}]} extra="进行中或驳回未取消的原单不能另开重复合作。"><Input.TextArea maxLength={1000} /></Form.Item> : null}
    </Form.Item>
  </>;
}
